"""Main-thread board adapter. Network and verified file caching live in the worker.

Positions are a versioned, per-card stream:
  * a drag writes ephemeral frames through the worker's live socket;
  * release writes one durable PATCH with the base revision;
  * snapshots and deltas never overwrite a card that is being dragged or has
    an unacknowledged local position.
"""
import hashlib
import json
import time
from pathlib import Path

import bpy

from ...integrations.remi_cloud.client import runtime
from ..board.assets import Asset

PROJECT_KEY="remi_cloud_project"
SCOPE_KEY="remi_cloud_board_scope"
# Blender board units are 300 wide and Y-up; the web board is 224 wide and Y-down.
RATIO=300.0/224.0
LIVE_INTERVAL=1/30


def web_position(position):
    return {"x":round(float(position[0])/RATIO,6),"y":round(-float(position[1])/RATIO,6)}


def local_position(point):
    return [float(point["x"])*RATIO,-float(point["y"])*RATIO]


def wire_point(point):
    """Only position fields, never a write-only baseRevision."""
    value={"x":point["x"],"y":point["y"]}
    if "parent" in point and point["parent"]:value["parent"]=point["parent"]
    return value


def configure_cache():
    if runtime.credential_root is None and not bpy.app.background:
        runtime.credential_root = Path(bpy.utils.user_resource("CONFIG", path="remi/credentials", create=True))
    if runtime.workspace_cache is None:
        runtime.workspace_cache=Path(bpy.utils.user_resource("DATAFILES",path="remi/cloud-workspaces",create=True))


def current(context):
    from . import projects
    selected=getattr(context.window_manager.remi_cloud,"project","default")
    if selected=="LOCAL" or projects.switching():return {}
    value=runtime.workspace_status()
    if value.get("project_id")!=selected:return {}
    state=runtime.status()
    if state.get("signed_in") is not True or not value.get("user_id") or state.get("user_id")!=value.get("user_id"):return {}
    if value.get("base_url")!=context.window_manager.remi_cloud.base_url:return {}
    if state.get("base_url",value["base_url"])!=value["base_url"]:return {}
    return value


def scope(value):
    return f"{value['base_url']}|{value['user_id']}|{value['project_id']}"


def can_edit(context,board,*,fast=False):
    """The selector, displayed catalog and worker must agree before a mutation."""
    from . import projects
    if board is None:return False
    state=context.window_manager.remi_cloud
    selected=state.project
    mounted=board.scene.get(SCOPE_KEY,"")
    if not mounted:
        if getattr(getattr(board,"cloud_sync",None),"scope",""):return False
        if selected=="LOCAL":return True
        if projects.switching() or state.signed_in:return False
        return fast or not runtime.status().get("signed_in")
    sync=getattr(board,"cloud_sync",None)
    if (projects.switching() or not sync or sync.scope!=mounted
            or selected!=sync.project_id or not mounted.startswith(state.base_url+"|")):
        return False
    if fast:return True
    value=current(context)
    return bool(value and scope(value)==mounted)


def marker(asset):
    value=asset.settings.get("cloud",{})
    return value if isinstance(value,dict) else {}


def active_cloud_job(asset):
    return bool(marker(asset).get("job") and asset.state in {"RUNNING","QUEUED"})


def signature(asset):
    if not asset.artifact:return ""
    try:
        path=Path(asset.artifact).resolve()
        if not path.is_file():return ""
        stamp=path.stat();return f"{path}:{stamp.st_mtime_ns}:{stamp.st_size}"
    except OSError:return ""


class BoardSync:
    def __init__(self,board):
        self.board=board;self.scope="";self.project_id="";self.revision=0;self.applying=False
        self.worker=None
        self.last_positions={};self.pending={};self.asset_pending={};self.deleted_pending={}
        # card_id -> {"point": wire point, "local_id": str, "cid": command id, "base": int}
        self.dirty={}
        # card_id -> last server revision applied locally.
        self.revisions={}
        self.remote_ids=set();self.notice="";self.previous_connected=False
        self.stale=False
        self.moves_revision=0;self.cards_revision=0
        self.previews={};self.deferred={};self.redraw=False
        self.next_scan=0.0
        self.live_seq=0;self.live_at=0.0;self.live_ended=True
        self.live_context_at=0.0;self.live_context={}

    def switch(self,context,value):
        from ..board import canvas
        board=self.board;wanted=scope(value)
        if wanted==self.scope and board.scene.get(SCOPE_KEY)==wanted:return True
        if context.window_manager.remi_image.busy or board.running or board.queue or board.runner.job is not None:
            self.notice="Finish local jobs before switching the shared project.";return False
        canvas.REMI_BOARD_OT_run._release_input(board)
        if self.scope:
            canvas.save_layout(context)
        elif board.catalog.assets:
            canvas.save_layout(context)  # Preserve the original local gallery before entering Cloud.
        self.scope=wanted;self.project_id=value["project_id"];self.revision=0
        self.last_positions={};self.pending={};self.asset_pending={};self.deleted_pending={}
        self.dirty={};self.revisions={};self.remote_ids=set()
        self.moves_revision=0;self.cards_revision=0
        self.previews.clear();self.deferred.clear();self.next_scan=0.0
        self.live_seq=0;self.live_at=0.0;self.live_ended=True
        self.live_context_at=0.0;self.live_context={}
        # Restore unsent moves before accepting the first remote snapshot.
        from ...integrations.remi_cloud.workspace_worker import scope_key
        outbox=Path(runtime.workspace_cache)/scope_key(value["base_url"],value["user_id"])/"outbox"
        self.outbox=outbox
        for path in sorted([*outbox.glob("*.json"), *outbox.glob("*.failed")]):
            try:
                command=json.loads(path.read_text())
                if command.get("project_id","default")!=value["project_id"]:continue
                if command.get("action")=="positions":
                    # A failed position must not become a permanent local override.
                    if path.suffix==".failed":continue
                    self._track_positions(command["id"],command["cards"],
                        command.get("local_ids",{}),command.get("local_id",""))
                elif command.get("action")=="asset":
                    stamp=command.get("signature","")
                    self.pending[command["id"]]={"kind":"asset","local_id":command["local_id"],"signature":stamp,"card_id":command["card_id"]}
                    self.asset_pending[command["local_id"]]=stamp
                elif command.get("action")=="delete" and path.suffix==".json":
                    self._track_delete(command["id"],command["local_id"],command.get("delete_files",False))
            except (OSError,ValueError,KeyError,TypeError):continue
        self.applying=True
        try:
            generation = getattr(board.scene, "remi_generation", None)
            if generation is not None and generation.three_d_backend == "INHERIT":
                # A fresh account/project defaults to its advertised Cloud model;
                # an explicit local IDOL/NCM choice survives project switches.
                generation.backend = "API"
            board.cleanup()
            board.scene[SCOPE_KEY]=wanted
            board.scene[PROJECT_KEY]=value["project_id"]
            board.load(context,[])
            board.selected.clear();board.group_selected.clear()
            canvas.store_selection(context,())
            board.queue=[];board.pending=[];board.running=""
        finally:self.applying=False
        return True

    def matches(self,value):
        scene=getattr(self.board,"scene",None)
        return bool(value and self.scope==scope(value) and (scene is None or scene.get(SCOPE_KEY)==self.scope))

    def command(self,context,action,**payload):
        value=current(context)
        if not self.matches(value):return None
        # `ready` only describes snapshot freshness. Local edits stay durable
        # while the worker refreshes metadata.
        try:
            return runtime.workspace_command(action,value["base_url"],expected_user_id=value["user_id"],
                                             project_id=value["project_id"],**payload)
        except (RuntimeError,OSError) as error:
            self.notice=str(error)
            return None

    def _track_delete(self,cid,local_id,delete_files):
        self.pending[cid]={"kind":"delete","local_id":local_id,"delete_files":delete_files}
        self.deleted_pending[local_id]=cid

    def request_delete(self,context,asset,delete_files):
        meta=marker(asset)
        if meta.get("scope")!=self.scope or active_cloud_job(asset) or asset.id in self.deleted_pending:
            return False
        cid=self.command(context,"delete",local_id=asset.id,card_id=meta["card_id"],
                         input=bool(meta.get("input")),job=bool(meta.get("job")),delete_files=delete_files)
        if not cid:return False
        self._track_delete(cid,asset.id,delete_files)
        return True

    def _aliases(self):
        aliases={}
        for asset in self.board.catalog.assets.values():
            meta=marker(asset)
            key=meta.get("card_id")
            if key and meta.get("scope")==self.scope and (key not in aliases or not asset.id.startswith("cloud-")):
                aliases[key]=asset.id
        return aliases

    def _position_key(self,asset):
        metadata=marker(asset)
        return metadata.get("card_id") or "asset-"+hashlib.sha256((self.scope+asset.id).encode()).hexdigest()[:40]

    def _local_wire(self,local_id):
        point=self.board.positions.get(local_id)
        if point is None:return None
        value=web_position(point)
        asset=self.board.catalog.assets.get(local_id)
        parent=self.board.catalog.assets.get(asset.parent) if asset else None
        parent_id=marker(parent).get("card_id") if parent else None
        if parent_id:value["parent"]=parent_id
        return value

    def _track_positions(self,cid,cards,local_ids,legacy_id=""):
        entries={}
        for key,point in cards.items():
            if not isinstance(point,dict):continue
            local_id=local_ids.get(key,legacy_id)
            value=wire_point(point)
            entries[key]={"point":value,"local_id":local_id}
            self.dirty[key]={**entries[key],"cid":cid,"base":point.get("baseRevision",0)}
            self.last_positions[key]=value
            self.previews.pop(local_id,None)
        self.pending[cid]={"kind":"positions","entries":entries}

    def collect(self,context):
        if self.applying:return
        value=current(context)
        if not self.matches(value):return
        board=self.board
        dragging=getattr(board,"dragging_positions",set())
        batches={True:[],False:[]}
        # Existing local/gallery assets never get bulk-uploaded by sign-in.
        # Only assets created in this shared project, or explicit board imports,
        # enter this isolated board namespace.
        for asset in list(board.catalog.assets.values()):
            meta=marker(asset)
            if meta.get("scope",self.scope)!=self.scope:continue
            # A hidden flag in a saved layout is not a new delete request.
            if asset.hidden or asset.id in self.deleted_pending:continue
            key=self._position_key(asset)
            stamp=signature(asset)
            uploadable=asset.state=="READY" and bool(stamp) and not (meta.get("job") and not meta.get("file_id"))
            if uploadable and stamp!=meta.get("signature") and self.asset_pending.get(asset.id)!=stamp:
                cid=self.command(context,"asset",local_id=asset.id,card_id=key,path=asset.artifact,signature=stamp,title=asset.label or asset.title or asset.kind.title(),expected_file_id=meta.get("file_id"))
                if cid:
                    self.pending[cid]={"kind":"asset","local_id":asset.id,"signature":stamp,"card_id":key}
                    self.asset_pending[asset.id]=stamp
                    asset.settings["cloud"]={**meta,"scope":self.scope,"card_id":key,"input":meta.get("input",True),"job":meta.get("job",False)}
            # Positions are committed once, on release or an explicit layout
            # change. A live drag is streamed separately and never persisted.
            position=board.positions.get(asset.id)
            if position is None or asset.id in dragging:continue
            dirty=self.dirty.get(key)
            if dirty and dirty.get("cid"):continue
            point=self._local_wire(asset.id)
            if point is None:continue
            if self.last_positions.get(key)==point and not dirty:continue
            base=int(self.revisions.get(key,0))
            batches[key not in self.last_positions and not dirty].append((key,asset.id,{**point,"baseRevision":base}))
        # A multi-selection is one edit. Keep the existing per-card revisions
        # and restart journal, but avoid a request and disk write per card.
        for only_missing,entries in batches.items():
            for offset in range(0,len(entries),256):
                group=entries[offset:offset+256]
                cards={key:point for key,_,point in group}
                local_ids={key:local_id for key,local_id,_ in group}
                cid=self.command(context,"positions",local_ids=local_ids,cards=cards,only_missing=only_missing)
                if cid:self._track_positions(cid,cards,local_ids)

    def _position_receipt(self,key,local_id,pending,result,error=None):
        remote=(result.get("cards") or {}).get(key) if isinstance(result,dict) else None
        applied=key in (result.get("applied") or []) if isinstance(result,dict) else False
        current=self.dirty.get(key)
        if not local_id:local_id=self._aliases().get(key,"")
        if remote and isinstance(remote,dict) and isinstance(remote.get("revision"),int):
            self.revisions[key]=remote["revision"]
        local=self._local_wire(local_id) if local_id else None
        sent=wire_point(pending["point"])
        if remote and isinstance(remote,dict):
            remote=wire_point(remote)
        if error:
            # Keep the local value and retry with the current server revision.
            if current:
                current["cid"]=None
                current["base"]=int(self.revisions.get(key,0))
            self.last_positions.pop(key,None)
            return
        if applied:
            if remote:
                self.last_positions[key]=remote
            if current:
                if local==sent or local==remote:
                    self.dirty.pop(key,None)
                else:
                    # The user moved again while this PATCH was in flight.
                    current["cid"]=None
                    current["base"]=int(self.revisions.get(key,0))
            return
        # Conflict or onlyMissing: the server's current card wins only if the
        # user has not produced a newer local position or an active drag.
        if remote:
            if local_id in getattr(self.board,"dragging_positions",set()):
                if current:
                    current["cid"]=None
                    current["base"]=int(self.revisions.get(key,0))
                return
            if local==sent:
                asset=self.board.catalog.assets.get(local_id)
                if asset is not None:
                    self.board.positions[local_id]=local_position(remote)
                self.last_positions[key]=self._local_wire(local_id) or remote
                self.dirty.pop(key,None)
            elif current:
                current["cid"]=None
                current["base"]=int(self.revisions.get(key,0))
                self.notice="This card moved on another device; your newest position is being sent."
        elif current and key in (result.get("rejected") or []):
            self.dirty.pop(key,None)
            self.last_positions[key]=local
            self.notice="This card was removed on another device."
        elif current:
            current["cid"]=None

    def apply_cards(self,cards,*,ephemeral=False,expires=None,aliases=None):
        board=self.board
        dragging=getattr(board,"dragging_positions",set())
        if aliases is None:aliases=self._aliases()
        changed=False
        now=time.monotonic()
        for key,point in cards.items():
            local_id=aliases.get(key)
            if local_id is None:continue
            if key in self.dirty or local_id in dragging:
                if not ephemeral:
                    previous=self.deferred.get(key)
                    if not previous or not point or point.get("revision",0)>previous.get("revision",0):
                        self.deferred[key]=point
                continue
            if point is None:
                if ephemeral:continue
                # A position tombstone alone does not delete the file or job.
                # Asset removal comes from the authenticated catalog snapshot.
                self.revisions.pop(key,None)
                self.last_positions[key]=self._local_wire(local_id)
                self.previews.pop(local_id,None)
                changed=True
                continue
            if not isinstance(point,dict):continue
            current=self.revisions.get(key,0)
            if ephemeral:
                if point.get("baseRevision",0)!=current:continue
                until=expires.get(key,0) if expires is not None else now+2.5
                if until<=now:continue
                position=local_position(point)
                if position==board.positions.get(local_id):self.previews.pop(local_id,None)
                else:self.previews[local_id]=(position,until)
                self.redraw=True
                continue
            revision=point.get("revision")
            if current and (not isinstance(revision,int) or revision<=current):continue
            if isinstance(revision,int):self.revisions[key]=revision
            self.previews.pop(local_id,None)
            board.positions[local_id]=local_position(point)
            asset=board.catalog.assets.get(local_id)
            parent=aliases.get(point.get("parent"))
            if asset is not None and parent:asset.parent=parent
            # Compare future edits in Blender's own rounded wire coordinates.
            self.last_positions[key]=self._local_wire(local_id)
            changed=True
        if changed:self.redraw=True
        return changed

    def apply_moves(self):
        changed=False
        now=time.monotonic()
        for local_id,(_,expires) in list(self.previews.items()):
            if expires<=now or local_id in self.board.dragging_positions:
                self.previews.pop(local_id,None)
                self.redraw=True
        if self.deferred and not getattr(self.board,"dragging_positions",None):
            ready={key for key in self.deferred if key not in self.dirty}
            if ready:changed=self.apply_cards({key:self.deferred.pop(key) for key in ready})
        for name in ("cards","moves"):
            value=runtime.workspace_moves(name)
            if value.get("scope")!=self.scope or value.get("project_id")!=self.project_id:continue
            revision=value.get("revision",0)
            if name=="cards" and revision>self.cards_revision:
                self.cards_revision=revision
                if value.get("cards"):changed=self.apply_cards(value["cards"]) or changed
            if name=="moves" and revision>self.moves_revision:
                self.moves_revision=revision
                if value.get("moves"):self.apply_cards(value["moves"],ephemeral=True,expires=value["expires"])
        return changed

    def apply(self,context,value):
        board=self.board;snapshot=value.get("snapshot",{})
        receipts=set(value.get("receipts",[]));errors=value.get("errors",{})
        positions=value.get("positions",{})
        incoming={a["id"]:a for a in snapshot.get("assets",[])}
        restarted=self.worker is not None and self.worker!=value.get("worker")
        self.worker=value.get("worker")
        for cid,receipt in value.get("uploads",{}).items():
            pending=self.pending.get(cid)
            if not pending or pending["kind"]!="asset" or not receipt.get("file"):continue
            asset=board.catalog.assets.get(pending["local_id"])
            if asset is None:continue
            file=receipt["file"]
            asset.settings["cloud"]={"scope":self.scope,"card_id":receipt["card_id"],"file_id":file["id"],"sha256":file["sha256"],"input":True,"job":marker(asset).get("job",False),"signature":pending["signature"]}
        for cid,pending in list(self.pending.items()):
            if cid not in receipts and cid not in errors:
                if not (restarted and pending["kind"]=="delete" and not (self.outbox/(cid+".json")).exists()):
                    continue
            if pending["kind"]=="delete":
                local_id=pending["local_id"]
                self.deleted_pending.pop(local_id,None)
                if cid in errors:self.notice=errors[cid]["message"]
                asset=board.catalog.assets.get(local_id)
                # Keep the source and retained versions until the worker has
                # confirmed removal and the new snapshot agrees.
                if (asset and cid in receipts and cid not in errors and pending["delete_files"]
                        and marker(asset).get("card_id") not in incoming):
                    shared={Path(p).resolve() for a in board.catalog.assets.values()
                            if a.id!=local_id for p in a.files()}
                    for item in asset.files():
                        try:
                            path=Path(item).resolve()
                            if path not in shared:path.unlink(missing_ok=True)
                        except OSError:
                            self.notice="The shared card was deleted. Some local files could not be removed."
            elif pending["kind"]=="positions":
                result=positions.get(cid,{})
                for key,entry in pending["entries"].items():
                    if self.dirty.get(key,{}).get("cid")==cid:
                        self._position_receipt(key,entry["local_id"],entry,result,errors.get(cid))
            else:
                if cid in errors:
                    self.notice=errors[cid]["message"]
                if pending["kind"]=="asset" and cid not in errors and self.asset_pending.get(pending["local_id"])==pending["signature"]:
                    self.asset_pending.pop(pending["local_id"],None)
                # Conflicted local file stays on its card; no automatic overwrite/retry.
            self.pending.pop(cid,None)
        # Prefer the local job/import card over an event-created placeholder.
        aliases=self._aliases()
        for asset in list(board.catalog.assets.values()):
            meta=marker(asset)
            if meta.get("scope")==self.scope and aliases.get(meta.get("card_id"))!=asset.id:
                board.forget(asset.id);board.catalog.assets.pop(asset.id,None)
        self.remote_ids=set(incoming)
        input_ids={i["id"] for i in snapshot.get("inputs",[])}
        file_owners={(a.get('file') or a['fileRef'])['id']:key for key,a in incoming.items() if a.get('file') or a.get('fileRef')}
        for key,remote in incoming.items():
            file=remote.get("file");job=remote.get("job")
            reference=file or remote.get('fileRef')
            local_id=aliases.get(key,"cloud-"+key);asset=board.catalog.assets.get(local_id)
            if local_id in self.deleted_pending:continue
            if asset and asset.hidden:
                # A rejected command (including an old .failed journal) must
                # restore visibility and reapply the same position revision.
                asset.hidden=False
                self.revisions.pop(key,None)
                self.last_positions.pop(key,None)
            if asset is None:
                kind=(reference or {}).get("kind") or remote.get("kind") or ("image" if job and job["operation"]=="generate_image" else "splat" if job and job["operation"]=="generate" else "mesh")
                asset=Asset(local_id,{"image":"IMAGE","splat":"SPLAT","mesh":"MESH"}[kind],title=remote["title"],operation="")
                board.catalog.assets[local_id]=asset;aliases[key]=local_id
            meta=marker(asset)
            dirty=bool(meta.get("signature") and signature(asset) and signature(asset)!=meta["signature"])
            if meta.get("job") and not meta.get("file_id"):dirty=False
            if meta.get('download_pending') and remote.get('path')==asset.artifact and remote.get('pathStamp'):
                try:
                    stamp=Path(asset.artifact).stat()
                    if [stamp.st_mtime_ns,stamp.st_size]==remote['pathStamp']:dirty=False
                except OSError:pass
            if not dirty and local_id not in self.asset_pending:
                path=remote.get("path","")
                waiting=asset.state=="SYNCING" or meta.get('download_pending',False)
                if path and path!=asset.artifact and (not file or meta.get("file_id")!=file["id"] or not signature(asset) or asset.state=="SYNCING"):
                    board.unload_preview(local_id);board.release_texture(local_id)
                    asset.artifact=path;asset.native_artifact=asset.package_artifact=asset.preview="";asset.preview_view=[]
                    board.dirty_previews.add(local_id)
                asset.title=remote["title"]
                state=job["status"] if job else "succeeded"
                asset.state={"succeeded":"READY","failed":"ERROR","canceled":"CANCELLED","queued":"QUEUED","running":"RUNNING"}.get(state,"RUNNING")
                asset.status="Ready" if asset.state=="READY" else job.get("stage","Working") if job else "Ready"
                asset.progress=float(job.get("progress",0)) if job else 1.0
                if reference and state=="succeeded" and not path and (
                        not signature(asset) or meta.get("file_id")!=reference["id"] or waiting):
                    asset.state="SYNCING"
                    download=remote.get('download',{})
                    phase=download.get('state')
                    asset.status={'queued':'Queued for download…','downloading':'Downloading shared asset…',
                                  'verifying':'Verifying download…','retrying':'Download interrupted; retrying…',
                                  'failed':'Download failed. Right-click to retry.'}.get(phase) or remote.get('downloadError') or 'Queued for download…'
                    asset.progress=min(.95,download.get('receivedBytes',0)/max(download.get('totalBytes',0),1))
                    if phase=='failed':
                        asset.state='ERROR';asset.status=download.get('error','Download failed.')+' Right-click to retry.'
                    elif value.get('stale'):
                        asset.state='ERROR';asset.status='Cloud sync stopped responding. Check the Cloud connection to reconnect.'
                if remote.get("uploadStatus"):
                    asset.state="SYNCING" if remote["uploadStatus"]=="uploading" else "ERROR"
                    asset.status="Uploading on another device…" if asset.state=="SYNCING" else "Upload failed on the source device; its local file is kept."
                    asset.progress=0.0
                if reference:
                    asset.kind={"image":"IMAGE","mesh":"MESH","splat":"SPLAT"}[reference["kind"]]
                asset.settings["cloud"]={"scope":self.scope,"card_id":key,"file_id":reference["id"] if reference else None,"sha256":file["sha256"] if file else None,"input":bool(remote.get("uploadStatus")) or key in input_ids, "job":bool(job),"signature":signature(asset),
                                         'download_failed':bool(remote.get('download',{}).get('state')=='failed' or value.get('stale') and reference and not path)}
                asset.settings['cloud']['download_pending']=bool(reference and not path and (waiting or asset.state in ('SYNCING','ERROR')))
            if local_id not in board.order:board.order.append(local_id)
        point_cards=snapshot.get("cards",{})
        for key,remote in incoming.items():
            local_id=aliases.get(key);asset=board.catalog.assets.get(local_id)
            if not asset or local_id in self.deleted_pending:continue
            point=point_cards.get(key)
            if key in self.dirty or local_id in getattr(board,"dragging_positions",set()):
                if point:self.apply_cards({key:point},aliases=aliases)
                continue
            if point and self.revisions.get(key,0)>point.get("revision",0):continue
            parent_key=(point or {}).get("parent")
            if not parent_key and remote.get("job"):
                parent_key=next((file_owners.get(k) for k in remote["job"]["inputFileIds"] if file_owners.get(k)),None)
            asset.parent=aliases.get(parent_key,"")
            if point:
                self.apply_cards({key:point},aliases=aliases)
            elif local_id not in board.positions:
                board.place_asset(local_id,asset.parent)
        for asset in list(board.catalog.assets.values()):
            meta=marker(asset)
            if meta.get("scope")==self.scope and meta.get("card_id") not in incoming and asset.id not in self.asset_pending and asset.id not in self.deleted_pending:
                if not asset.hidden and ((meta.get("job") and not meta.get("file_id")) or (signature(asset) and signature(asset)!=meta.get("signature"))):
                    self.notice="A shared card was deleted while you had local edits. Your local file is kept.";continue
                board.forget(asset.id);board.catalog.assets.pop(asset.id,None)
                self.previews.pop(asset.id,None)
                key=meta.get("card_id")
                self.revisions.pop(key,None);self.last_positions.pop(key,None)
                self.deferred.pop(key,None)
        self.revision=value["revision"]
        self.stale=bool(value.get('stale'))

    def tick(self,context):
        now=time.monotonic()
        if self.scope and now<self.next_scan and can_edit(context,self.board,fast=True):
            if self.apply_moves():
                from ..board import canvas
                canvas.save_layout(context)
            return
        self.next_scan=now+0.1
        value=current(context)
        if not value or not value.get("ready"):
            if value and value.get('stale') and self.scope==scope(value):
                for asset in self.board.catalog.assets.values():
                    meta=marker(asset)
                    if meta.get('download_pending') or asset.state=='SYNCING' and meta.get('file_id'):
                        asset.state='ERROR';asset.status='Cloud sync stopped responding. Check the Cloud connection to reconnect.'
                        meta.update(download_failed=True,download_pending=True)
                self.stale=True
            account=runtime.status()
            if (self.scope or self.board.scene.get(SCOPE_KEY)) and (not account.get("signed_in") or getattr(context.window_manager.remi_cloud,"project",None)=="LOCAL" or
                    self.scope.split("|")[1:2]!=[account.get("user_id")]):
                from ..board import canvas
                self.applying=True
                try:
                    canvas.REMI_BOARD_OT_run._release_input(self.board)
                    canvas.save_layout(context);self.board.cleanup()
                    self.previews.clear();self.deferred.clear()
                    self.board.scene.pop(SCOPE_KEY,None);self.board.scene.pop(PROJECT_KEY,None)
                    self.board.load(context,canvas.gallery_entries(context))
                    self.board.selected.clear();self.board.group_selected.clear()
                    canvas.store_selection(context,())
                    self.__init__(self.board)
                finally:self.applying=False
                return
            # Snapshot freshness must not starve local writes.
            if value and self.scope and scope(value)==self.scope:
                if self.apply_moves():
                    from ..board import canvas
                    canvas.save_layout(context)
                self.collect(context)
            return
        if not self.switch(context,value):return
        if (self.worker!=value.get("worker") or self.revision!=value.get("revision") or self.stale!=bool(value.get('stale'))) and not self.board.navigating() and self.board.orbit_drag is None:
            self.applying=True
            try:
                self.apply(context,value)
                from ..board import canvas
                canvas.save_layout(context)
            finally:self.applying=False
        if self.apply_moves():
            from ..board import canvas
            canvas.save_layout(context)
        self.collect(context)

    def _live_cards(self,identifiers):
        cards={}
        for local_id in list(identifiers)[:64]:
            asset=self.board.catalog.assets.get(local_id)
            if asset is None or marker(asset).get("scope",self.scope)!=self.scope:continue
            point=self._local_wire(local_id)
            if point is None:continue
            key=self._position_key(asset)
            point["baseRevision"]=int(self.revisions.get(key,0))
            cards[key]=point
        return cards

    def live_move(self,context,identifiers):
        """Write the latest drag frame for the worker; never touches the outbox."""
        now=time.monotonic()
        if hasattr(self.board,"scene") and not can_edit(context,self.board,fast=True):return
        if getattr(self.board,"texture_drop",None):
            # Undo any already shared approach frame as soon as the drop
            # becomes a texture operation. Never publish the hover position.
            self.end_live(identifiers,restore=True)
            return
        if now-self.live_at<LIVE_INTERVAL:return
        if now-self.live_context_at>0.5:
            self.live_context=current(context);self.live_context_at=now
        value=self.live_context
        if not value or self.scope!=scope(value):return
        cards=self._live_cards(identifiers)
        if not cards:return
        self.live_seq+=1;self.live_at=now;self.live_ended=False
        runtime.workspace_live({"scope":self.scope,"project_id":self.project_id,
            "seq":self.live_seq,"active":True,"cards":cards})

    def end_live(self,identifiers=None,*,restore=False):
        """Send the restored/final position once, then stop the preview stream."""
        if self.live_ended:return
        cards=self._live_cards(identifiers or ())
        if restore:
            cards={key:{**self.last_positions[key],"baseRevision":point["baseRevision"]}
                   for key,point in cards.items() if key in self.last_positions}
        self.live_seq+=1;self.live_ended=True
        runtime.workspace_live({"scope":self.scope,"project_id":self.project_id,
            "seq":self.live_seq,"active":False,"cards":cards})


def get_sync(board):
    if not hasattr(board,"cloud_sync"):board.cloud_sync=BoardSync(board)
    return board.cloud_sync


def tick(context):
    from ..board import canvas
    board=canvas.BOARD
    if board is not None:
        from . import projects
        if projects.switching():projects.tick(context)
        # The user may be editing in a separate scene while Cloud events arrive.
        with context.temp_override(scene=board.scene,view_layer=board.view_layer):
            sync=get_sync(board)
            sync.tick(context)
            if sync.redraw:
                sync.redraw=False
                area=canvas.board_area(board)
                if area is not None:area.tag_redraw()


def saved(context):
    from ..board import canvas
    board=canvas.BOARD
    if board is not None:
        with context.temp_override(scene=board.scene,view_layer=board.view_layer):
            get_sync(board).collect(context)


def live(context,identifiers):
    from ..board import canvas
    board=canvas.BOARD
    if board is not None:
        with context.temp_override(scene=board.scene,view_layer=board.view_layer):
            get_sync(board).live_move(context,identifiers)


def end_live(context,identifiers=None):
    from ..board import canvas
    board=canvas.BOARD
    if board is not None:
        with context.temp_override(scene=board.scene,view_layer=board.view_layer):
            sync=get_sync(board)
            if can_edit(context,board):
                sync.end_live(identifiers)
            else:
                sync.live_ended=True
                sync.live_context_at=0.0


def gallery(context):
    # Keep editable snapshots in a local filesystem namespace that includes
    # account/project identity. Existing local galleries retain their old path.
    original=str(Path(bpy.path.abspath(context.scene.remi_image.output)).resolve())
    key=context.scene.get(SCOPE_KEY)
    # A worker transition must never redirect a mounted Cloud layout or
    # its watched folder to the local gallery.
    return str(Path(original)/".remi-cloud"/hashlib.sha256(key.encode()).hexdigest()) if key else original
