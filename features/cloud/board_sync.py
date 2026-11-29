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
    value=runtime.workspace_status()
    state=runtime.status()
    if getattr(context.window_manager.remi_cloud,"project","default")=="LOCAL":return {}
    if state.get("signed_in") is not True or not value.get("user_id") or state.get("user_id")!=value.get("user_id"):return {}
    if value.get("base_url")!=context.window_manager.remi_cloud.base_url:return {}
    return value


def scope(value):
    return f"{value['base_url']}|{value['user_id']}|{value['project_id']}"


def marker(asset):
    value=asset.settings.get("cloud",{})
    return value if isinstance(value,dict) else {}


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
        self.last_positions={};self.pending={};self.asset_pending={};self.deleted_pending={}
        # card_id -> {"point": wire point, "local_id": str, "cid": command id, "base": int}
        self.dirty={}
        # card_id -> last server revision applied locally.
        self.revisions={}
        self.remote_ids=set();self.notice="";self.previous_connected=False
        self.stale=False
        self.moves_revision=0
        self.live_seq=0;self.live_at=0.0;self.live_ended=True
        self.live_context_at=0.0;self.live_context={}

    def switch(self,context,value):
        from ..board import canvas
        board=self.board;wanted=scope(value)
        if wanted==self.scope:return True
        if context.window_manager.remi_image.busy or board.running or board.queue or board.runner.job is not None:
            self.notice="Finish local jobs before switching the shared project.";return False
        if self.scope:
            canvas.save_layout(context)
        elif board.catalog.assets:
            canvas.save_layout(context)  # Preserve the original local gallery before entering Cloud.
        self.scope=wanted;self.project_id=value["project_id"];self.revision=0
        self.last_positions={};self.pending={};self.asset_pending={};self.deleted_pending={}
        self.dirty={};self.revisions={};self.remote_ids=set();self.moves_revision=0
        self.live_seq=0;self.live_at=0.0;self.live_ended=True
        self.live_context_at=0.0;self.live_context={}
        # Restore unsent moves before accepting the first remote snapshot.
        from ...integrations.remi_cloud.workspace_worker import scope_key
        outbox=Path(runtime.workspace_cache)/scope_key(value["base_url"],value["user_id"])/"outbox"
        for path in sorted([*outbox.glob("*.json"), *outbox.glob("*.failed")]):
            try:
                command=json.loads(path.read_text())
                if command.get("project_id","default")!=value["project_id"]:continue
                if command.get("action")=="positions":
                    # A failed position must not become a permanent local override.
                    if path.suffix==".failed":continue
                    for key,point in command["cards"].items():
                        if isinstance(point,dict):
                            wire=wire_point(point)
                            self.pending[command["id"]]={"kind":"position","card_id":key,
                                "local_id":command.get("local_id",""),"point":wire}
                            self.dirty[key]={"point":wire,"local_id":command.get("local_id",""),
                                             "cid":command["id"],"base":point.get("baseRevision",0)}
                            self.last_positions[key]=wire
                elif command.get("action")=="asset":
                    stamp=command.get("signature","")
                    self.pending[command["id"]]={"kind":"asset","local_id":command["local_id"],"signature":stamp,"card_id":command["card_id"]}
                    self.asset_pending[command["local_id"]]=stamp
                elif command.get("action")=="delete":
                    self.deleted_pending[command["local_id"]]=command["id"]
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
            board.queue=[];board.pending=[];board.running=""
        finally:self.applying=False
        return True

    def command(self,context,action,**payload):
        value=current(context)
        if not value or self.scope!=scope(value):return None
        # `ready` only describes snapshot freshness. Local edits stay durable
        # while the worker refreshes metadata.
        try:
            return runtime.workspace_command(action,value["base_url"],project_id=value["project_id"],**payload)
        except (RuntimeError,OSError) as error:
            self.notice=str(error)
            return None

    def _aliases(self):
        ordered=sorted(self.board.catalog.assets.values(),key=lambda a:not a.id.startswith("cloud-"))
        return {marker(a).get("card_id"):a.id for a in ordered if marker(a).get("scope")==self.scope}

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

    def collect(self,context):
        if self.applying:return
        value=current(context)
        if not value or scope(value)!=self.scope:return
        board=self.board
        dragging=getattr(board,"dragging_positions",set())
        # Existing local/gallery assets never get bulk-uploaded by sign-in.
        # Only assets created in this shared project, or explicit board imports,
        # enter this isolated board namespace.
        for asset in list(board.catalog.assets.values()):
            meta=marker(asset)
            if asset.hidden:
                if meta.get("card_id") and asset.id not in self.deleted_pending:
                    cid=self.command(context,"delete",local_id=asset.id,card_id=meta["card_id"],input=bool(meta.get("input")),job=bool(meta.get("job")))
                    if cid:self.pending[cid]={"kind":"delete","local_id":asset.id};self.deleted_pending[asset.id]=cid
                continue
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
            cid=self.command(context,"positions",local_id=asset.id,
                cards={key:{**point,"baseRevision":base}},
                only_missing=key not in self.last_positions and not dirty)
            if cid:
                self.pending[cid]={"kind":"position","card_id":key,"local_id":asset.id,"point":point}
                self.dirty[key]={"point":point,"local_id":asset.id,"cid":cid,"base":base}
                self.last_positions[key]=point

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
                self.last_positions[key]=remote
                self.dirty.pop(key,None)
            elif current:
                current["cid"]=None
                current["base"]=int(self.revisions.get(key,0))
                self.notice="This card moved on another device; your newest position is being sent."
        elif current:
            current["cid"]=None

    def apply_cards(self,cards,*,ephemeral=False,authoritative=False):
        board=self.board
        dragging=getattr(board,"dragging_positions",set())
        aliases=self._aliases()
        for key,point in cards.items():
            local_id=aliases.get(key) or ("cloud-"+key if "cloud-"+key in board.catalog.assets else None)
            if local_id is None:continue
            if key in self.dirty or local_id in dragging:continue
            if point is None:
                board.forget(local_id);board.catalog.assets.pop(local_id,None)
                self.revisions.pop(key,None);self.last_positions.pop(key,None)
                continue
            if not isinstance(point,dict):continue
            if ephemeral:
                base=point.get("baseRevision",0)
                if not isinstance(base,int) or base<self.revisions.get(key,0):continue
                board.positions[local_id]=local_position(point)
                asset=board.catalog.assets.get(local_id)
                parent=aliases.get(point.get("parent")) if "parent" in point else None
                if asset is not None and parent:asset.parent=parent
                self.last_positions[key]=wire_point(point)
                continue
            revision=point.get("revision")
            if not authoritative and isinstance(revision,int) and revision<=self.revisions.get(key,0):continue
            if isinstance(revision,int):self.revisions[key]=revision
            board.positions[local_id]=local_position(point)
            asset=board.catalog.assets.get(local_id)
            parent=aliases.get(point.get("parent")) if "parent" in point else None
            if asset is not None and parent:asset.parent=parent
            self.last_positions[key]=wire_point(point)

    def apply_moves(self):
        value=runtime.workspace_moves()
        if not isinstance(value,dict) or value.get("project_id")!=self.project_id:return False
        revision=value.get("revision",0)
        if not isinstance(revision,int) or revision<=self.moves_revision:return False
        self.moves_revision=revision
        cards=value.get("cards")
        moves=value.get("moves")
        if isinstance(cards,dict) and cards:self.apply_cards(cards,ephemeral=False)
        if isinstance(moves,dict) and moves:self.apply_cards(moves,ephemeral=True)
        return bool(isinstance(cards,dict) and cards)

    def force_positions(self,identifiers):
        """Make the next collect write these cards, even when they match the server."""
        for local_id in identifiers:
            asset=self.board.catalog.assets.get(local_id)
            if asset is None:continue
            key=self._position_key(asset)
            self.last_positions.pop(key,None)
            if key in self.dirty and not self.dirty[key].get("cid"):self.dirty.pop(key,None)

    def apply(self,context,value):
        board=self.board;snapshot=value.get("snapshot",{})
        receipts=set(value.get("receipts",[]));errors=value.get("errors",{})
        positions=value.get("positions",{})
        for cid,receipt in value.get("uploads",{}).items():
            pending=self.pending.get(cid)
            if not pending or pending["kind"]!="asset" or not receipt.get("file"):continue
            asset=board.catalog.assets.get(pending["local_id"])
            if asset is None:continue
            file=receipt["file"]
            asset.settings["cloud"]={"scope":self.scope,"card_id":receipt["card_id"],"file_id":file["id"],"sha256":file["sha256"],"input":True,"job":marker(asset).get("job",False),"signature":pending["signature"]}
        for cid,pending in list(self.pending.items()):
            if cid not in receipts and cid not in errors:continue
            if pending["kind"]=="position":
                result=positions.get(cid,{})
                self._position_receipt(pending["card_id"],pending.get("local_id",""),pending,
                                       result,errors.get(cid))
            else:
                if cid in errors:
                    self.notice=errors[cid]["message"]
                if pending["kind"]=="asset" and cid not in errors and self.asset_pending.get(pending["local_id"])==pending["signature"]:
                    self.asset_pending.pop(pending["local_id"],None)
                # Conflicted local file stays on its card; no automatic overwrite/retry.
            self.pending.pop(cid,None)
        # Prefer the local job/import card over an event-created placeholder.
        aliases=self._aliases()
        ordered=sorted(board.catalog.assets.values(),key=lambda a:not a.id.startswith("cloud-"))
        for asset in ordered:
            meta=marker(asset)
            if meta.get("scope")==self.scope and aliases.get(meta.get("card_id"))!=asset.id:
                board.forget(asset.id);board.catalog.assets.pop(asset.id,None)
        aliases=self._aliases()
        incoming={a["id"]:a for a in snapshot.get("assets",[])}
        self.remote_ids=set(incoming)
        file_owners={(a.get('file') or a['fileRef'])['id']:key for key,a in incoming.items() if a.get('file') or a.get('fileRef')}
        for key,remote in incoming.items():
            file=remote.get("file");job=remote.get("job")
            reference=file or remote.get('fileRef')
            local_id=aliases.get(key,"cloud-"+key);asset=board.catalog.assets.get(local_id)
            if asset and local_id in self.deleted_pending:continue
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
                asset.settings["cloud"]={"scope":self.scope,"card_id":key,"file_id":reference["id"] if reference else None,"sha256":file["sha256"] if file else None,"input":bool(remote.get("uploadStatus")) or key in {i["id"] for i in snapshot.get("inputs",[])}, "job":bool(job),"signature":signature(asset),
                                         'download_failed':bool(remote.get('download',{}).get('state')=='failed' or value.get('stale') and reference and not path)}
                asset.settings['cloud']['download_pending']=bool(reference and not path and (waiting or asset.state in ('SYNCING','ERROR')))
            if local_id not in board.order:board.order.append(local_id)
        point_cards=snapshot.get("cards",{})
        for key,remote in incoming.items():
            local_id=aliases.get(key);asset=board.catalog.assets.get(local_id)
            if not asset:continue
            point=point_cards.get(key)
            parent_key=(point or {}).get("parent")
            if not parent_key and remote.get("job"):
                parent_key=next((file_owners.get(k) for k in remote["job"]["inputFileIds"] if file_owners.get(k)),None)
            asset.parent=aliases.get(parent_key,"")
            if point:
                self.apply_cards({key:point},authoritative=True)
            elif local_id not in board.positions:
                board.place_asset(local_id,asset.parent)
        for asset in list(board.catalog.assets.values()):
            meta=marker(asset)
            if meta.get("scope")==self.scope and meta.get("card_id") not in incoming and asset.id not in self.asset_pending and asset.id not in self.deleted_pending:
                if (meta.get("job") and not meta.get("file_id")) or (signature(asset) and signature(asset)!=meta.get("signature")):
                    self.notice="A shared card was deleted while you had local edits. Your local file is kept.";continue
                board.forget(asset.id);board.catalog.assets.pop(asset.id,None)
        self.revision=value["revision"]
        self.stale=bool(value.get('stale'))

    def tick(self,context):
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
            if self.scope and (not account.get("signed_in") or getattr(context.window_manager.remi_cloud,"project",None)=="LOCAL" or
                    self.scope.split("|")[1:2]!=[account.get("user_id")]):
                from ..board import canvas
                self.applying=True
                try:
                    canvas.save_layout(context);self.board.cleanup()
                    self.board.scene.pop(SCOPE_KEY,None);self.board.scene.pop(PROJECT_KEY,None)
                    self.board.load(context,canvas.gallery_entries(context));self.scope="";self.revision=0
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
        if (self.revision!=value.get("revision") or self.stale!=bool(value.get('stale'))) and not self.board.navigating() and self.board.orbit_drag is None:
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
            if asset is None:continue
            point=self._local_wire(local_id)
            if point is None:continue
            key=self._position_key(asset)
            point["baseRevision"]=int(self.revisions.get(key,0))
            cards[key]=point
        return cards

    def live_move(self,context,identifiers):
        """Write the latest drag frame for the worker; never touches the outbox."""
        now=time.monotonic()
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

    def end_live(self,identifiers=None):
        """Send the restored/final position once, then stop the preview stream."""
        if self.live_ended:return
        cards=self._live_cards(identifiers or ())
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
        # The user may be editing in a separate scene while Cloud events arrive.
        with context.temp_override(scene=board.scene,view_layer=board.view_layer):
            get_sync(board).tick(context)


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
            get_sync(board).end_live(identifiers)


def force_positions(context,identifiers):
    from ..board import canvas
    board=canvas.BOARD
    if board is not None:
        with context.temp_override(scene=board.scene,view_layer=board.view_layer):
            get_sync(board).force_positions(identifiers)


def gallery(context):
    # Keep editable snapshots in a local filesystem namespace that includes
    # account/project identity. Existing local galleries retain their old path.
    original=str(Path(bpy.path.abspath(context.scene.remi_image.output)).resolve())
    key=context.scene.get(SCOPE_KEY)
    value=current(context)
    if not value or key!=scope(value):key=None
    return str(Path(original)/".remi-cloud"/hashlib.sha256(key.encode()).hexdigest()) if key else original
