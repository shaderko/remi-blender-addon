"""Isolated shared-SDK process. Persistent sessions use OS-protected storage."""
import json
from pathlib import Path
import signal
import sys

# Isolated Python (-I) does not import sibling files automatically.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from protocol import CloudError, CloudSession
from jobs import CloudRequest
from sdk.errors import ProtocolError
from sdk.atomic import write_json
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from integrations.credentials.vault import Vault, StorageError
from credentials import scope as credential_scope, save as save_credential, restore as restore_credential

stopping = False


def stop(_signal, _frame):
    global stopping
    stopping = True
    raise SystemExit


def main(directory):
    session = None
    root = Path(directory)
    request_id = 0
    work = None
    caps = None
    workspace = None
    vault = None
    persistence_notice = ""
    def connected(profile):
        nonlocal caps,workspace
        # Account authentication does not depend on the generation API being
        # deployed. Forget stale admission flags before every discovery attempt.
        caps = None
        try:
            caps = session.capabilities()
        except CloudError:
            message = "Signed in. Generation availability could not be checked. Refresh to retry."
        else:
            message = "Cloud connected." if caps["enabled"] else "Signed in. Cloud generation is not enabled on this server yet."
        publish({"state":"signed_in", **profile, "message":message + persistence_notice})
        cache=command.get("workspace_cache")
        if cache and workspace is None:
            from workspace_worker import WorkspaceWorker
            workspace=WorkspaceWorker(session,root,cache);workspace.start()
        elif workspace is not None:
            if not workspace.thread.is_alive():
                workspace.close()
                from workspace_worker import WorkspaceWorker
                workspace=WorkspaceWorker(session,root,cache);workspace.start()
            else:
                workspace.retry_downloads.set();workspace.changed.set()

    def publish(value):
        # This file may contain public profile/code metadata, never a bearer,
        # secret device_code, raw HTTP body or exception traceback.
        profile = session.profile if session is not None else None
        account = {"signed_in":False}
        if profile:
            account = {"signed_in":True, **profile, "base_url":session.base_url,
                       "project_id":session.project_id or "default"}
            if work is not None and work.intent["user_id"] == profile["user_id"]:
                # A workspace switch must never relabel an in-flight request.
                account["project_id"] = work.intent.get("project_id") or "default"
                account["request_path"] = str(work.path)
        if work is not None and "request_path" not in account:
            value = {"state":"error","message":"Sign in to the original Cloud account to resume."}
        value = {**account, **({"capabilities":caps} if profile and caps else {}),**value,"request_id":request_id}
        allowed = {key:value[key] for key in ("request_id","state","message","user_code","verification_url","email","user_id","base_url","project_id","capabilities","signed_in","request_path","operation","job_id","progress","billing","output_path","error_code","retryable") if key in value}
        write_json(root/'status.json',allowed)
    try:
        publish({"state":"signed_out","message":"Sign in to Remi Cloud."})
        for line in sys.stdin:
            if stopping: break
            work = None
            try:
                if len(line)>16384: raise CloudError("Cloud command exceeds its limit.")
                command = json.loads(line)
                request_id = command.get("request_id",0)
                action = command.get("action")
                if action == "close": break
                if command.get("credential_root"):
                    vault = Vault(command["credential_root"])
                if action == "restore":
                    if vault is None:
                        publish({"state":"signed_out","message":"Sign in to Remi Cloud."})
                        continue
                    restored = restore_credential(vault, command["base_url"])
                    if restored is None:
                        publish({"state":"signed_out","message":"Sign in to Remi Cloud."})
                    else:
                        session = restored
                        connected(session.profile)
                elif action == "login":
                    if session is not None and session.base_url != command["base_url"]:
                        if workspace:workspace.close();workspace=None
                        # Switching endpoints keeps each saved login isolated.
                        session.clear()
                        session = None
                        caps = None
                    if session is None and vault is not None:
                        try:
                            session = restore_credential(vault, command["base_url"])
                        except StorageError as error:
                            persistence_notice = " " + str(error)
                        except CloudError:
                            # Keep saved credentials on a temporary network failure.
                            raise
                    session = session or CloudSession(command["base_url"])
                    profile = session.login(publish,lambda:stopping)
                    if vault is not None:
                        try:
                            save_credential(vault, session)
                        except StorageError as error:
                            persistence_notice = " " + str(error)
                    connected(profile)
                elif action == "status":
                    if session is None and vault is not None:
                        session = restore_credential(vault, command["base_url"])
                    if session is None or session.base_url != command["base_url"]:
                        raise CloudError("Sign in to the original Remi Cloud server first.")
                    profile = session.status()
                    connected(profile)
                elif action == "logout":
                    # Clear durable credentials first so automatic restoration
                    # cannot undo explicit sign-out, even if revocation fails.
                    if vault is not None:
                        saved = vault.load(credential_scope(command["base_url"]))
                        vault.clear(credential_scope(command["base_url"]))
                        if session is None and isinstance(saved, dict) and isinstance(saved.get("token"), str):
                            session = CloudSession(command["base_url"])
                            session._token = saved["token"]
                    if workspace:workspace.close();workspace=None
                    revoked = session.logout() if session is not None else True
                    session = None
                    caps = None
                    publish({"state":"signed_out","message":"Signed out." if revoked else "Local login cleared; server revocation was not confirmed. Review your Remi Cloud sessions."})
                elif action in ("generate","resume"):
                    if session is None or session.base_url != command["base_url"]:
                        raise CloudError("Sign in to the original Remi Cloud server first.")
                    profile = session.status()
                    if command.get("user_id", profile["user_id"]) != profile["user_id"]:
                        raise CloudError("Your Cloud account changed. Refresh before generating or resuming.")
                    wanted=command.get("project_id")
                    if wanted!=session.project_id:raise CloudError("Choose the original project and wait for its board to connect before generating or resuming.",code="project_changed")
                    if action == "generate":
                        caps = session.capabilities()
                        operation=command.get("operation")
                        if not caps["enabled"] or not caps["operations"].get(operation,False):
                            raise CloudError("Cloud generation is not enabled on this server. No new work was submitted.")
                        source = command.get("cloud_source")
                        if source is not None:
                            expected = f"{session.base_url}|{profile['user_id']}|{wanted or 'default'}"
                            if not isinstance(source, dict) or source.get("scope") != expected:
                                raise CloudError("The selected image belongs to another account or project.")
                        work=CloudRequest.create(session,command.get("output"),operation,cloud_source=source,
                            prompt=command.get("prompt"),image=command.get("image"),options=command.get("options"),max_cost_eur=command.get("max_cost_eur",""))
                    else:
                        work=CloudRequest(command["request_path"],session)
                    if work.intent.get("project_id") != wanted:
                        work = None
                        raise CloudError("The selected Cloud project changed. No work was submitted.", code="project_changed")
                    publish({"state":"working","message":"Checking the saved Cloud request."})
                    if not (work.directory/"job.json").exists():
                        result=work.submit()
                        publish(result)
                        if result.get("state") in ("job_ready","job_failed"):
                            continue
                    for result in work.watch(cancelled=lambda:stopping):
                        publish(result)
                else: raise CloudError("Unsupported Cloud command.")
            except StorageError as error:
                publish({"state":"error","message":str(error),"error_code":"credential_store_unavailable","retryable":False})
            except CloudError as error:
                publish({"state":"error","message":str(error),"error_code":error.code,"retryable":error.retryable})
            except (OSError,ValueError,KeyError,TypeError,ProtocolError):
                publish({"state":"error","message":"The Cloud request failed. No result was imported."})
    finally:
        if workspace:workspace.close()
        if session is not None: session.clear()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM,stop)
    main(sys.argv[1])
