"""Receive Unity hierarchy FBX files in a normally opened Blender session."""

import importlib.util
import json
import os
from pathlib import Path
import socket
import time
import traceback

import bpy
from bpy.app.handlers import persistent

bl_info = {
    "name": "Blender Bridge Append Receiver",
    "author": "Blender Bridge",
    "version": (0, 1, 21),
    "blender": (4, 3, 0),
    "description": "Append a Unity hierarchy to the open file with Shift+Alt+F9 in Unity",
    "category": "Import-Export",
}

_PORT = 35972
_server = None
_clients = {}
_confirmed_targets = {}
_importer = None


def _bridge():
    global _importer
    if _importer is None:
        path = Path(__file__).with_name("blender-bridge-injector.py")
        spec = importlib.util.spec_from_file_location("unity_append_importer", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _importer = module
    return _importer


class WM_OT_append_unity_hierarchy(bpy.types.Operator):
    bl_idname = "wm.append_unity_hierarchy"
    bl_label = "Append Unity Hierarchy"
    bl_options = {'UNDO', 'INTERNAL'}

    filepath: bpy.props.StringProperty(subtype='FILE_PATH')

    def execute(self, context):
        before = set(bpy.data.objects)
        try:
            if not _bridge().UnityModelExporter(self.filepath).load_model(append=True):
                raise RuntimeError("FBX import did not finish. ASCII FBX requires the Better FBX importer.")
        except Exception as exc:
            for obj in set(bpy.data.objects) - before:
                bpy.data.objects.remove(obj, do_unlink=True)
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


def _append_path(raw):
    path = Path(raw)
    if not path.is_absolute() or not path.is_file():
        raise ValueError("FBX or material request file is missing")
    model = path
    if path.suffix.lower() == ".bridge-import":
        with path.open(encoding="utf-8-sig") as handle:
            model = Path(json.load(handle)["model_path"])
    if model.suffix.lower() != ".fbx" or not model.is_absolute() or not model.is_file():
        raise ValueError("Expected an existing FBX")
    return str(path)


def _handle(client, line):
    if line == "PING":
        client.sendall(b"PONG\n")
    elif line == "MATERIALS?":
        client.sendall(b"MATERIALS_V2\n")
    elif line == "TARGET?":
        _confirmed_targets[client] = bpy.data.filepath
        client.sendall(((bpy.data.filepath or "(unsaved)") + "\n").encode())
    elif line.startswith("APPEND|"):
        if _confirmed_targets.get(client, bpy.data.filepath) != bpy.data.filepath:
            raise ValueError("Destination file changed. Retry with the intended file open")
        path = _append_path(line[7:])
        if bpy.context.mode != "OBJECT":
            raise ValueError("Switch the destination Blender window to Object Mode, then retry")
        # Acknowledge before a potentially slow import. Only this main-thread tick
        # can change the scene between the acknowledgement and the operator.
        client.sendall(b"OK\n")
        try:
            bpy.ops.wm.append_unity_hierarchy('EXEC_DEFAULT', True, filepath=path)
            _bridge()._bring_window_to_front()
        except RuntimeError as exc:
            print(f"Blender Bridge: {exc}")
            message = str(exc)
            bpy.context.window_manager.popup_menu(
                lambda menu, _: menu.layout.label(text=message), title="Blender Bridge", icon='ERROR')
    else:
        raise ValueError("This Blender window accepts APPEND only")


@persistent
def _disconnect_clients(_=None):
    for client in tuple(_clients):
        client.close()
    _clients.clear()
    _confirmed_targets.clear()


def _poll():
    global _server
    if _server is None:
        listener = socket.socket()
        try:
            listener.bind(("127.0.0.1", _PORT))
            listener.listen(4)
            listener.setblocking(False)
        except OSError:
            listener.close()
            return 2.0
        _server = listener
    try:
        client, _ = _server.accept()
        client.setblocking(False)
        _clients[client] = (bytearray(), time.monotonic())
    except BlockingIOError:
        pass
    for client, (buffer, started) in tuple(_clients.items()):
        try:
            if time.monotonic() - started < 60:
                chunk = client.recv(8192)
                if chunk:
                    buffer.extend(chunk)
                    if len(buffer) > 65536:
                        raise ValueError("Request too long")
                    while b"\n" in buffer:
                        end = buffer.index(b"\n")
                        line = bytes(buffer[:end]).decode().rstrip("\r")
                        del buffer[:end + 1]
                        _handle(client, line)
                    continue
        except BlockingIOError:
            continue
        except (ValueError, KeyError, OSError) as exc:
            try:
                client.sendall(f"ERR|{exc}\n".encode())
            except OSError:
                pass
        except Exception:
            traceback.print_exc()
        client.close()
        _clients.pop(client, None)
        _confirmed_targets.pop(client, None)
    return 0.05


def register():
    bpy.utils.register_class(WM_OT_append_unity_hierarchy)
    if not bpy.app.background and not os.environ.get("BLENDER_BRIDGE_INJECTOR"):
        bpy.app.handlers.load_pre.append(_disconnect_clients)
        bpy.app.timers.register(_poll, persistent=True)


def unregister():
    global _server
    if bpy.app.timers.is_registered(_poll):
        bpy.app.timers.unregister(_poll)
    if _disconnect_clients in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_disconnect_clients)
    _disconnect_clients()
    if _server is not None:
        _server.close()
        _server = None
    bpy.utils.unregister_class(WM_OT_append_unity_hierarchy)
