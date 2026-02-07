import socket
import threading
import json
import os

HOST = "10.44.24.138"
PORT = 5000
HEADER_LEN = 10
UPLOAD_DIR = "uploads"

os.makedirs(UPLOAD_DIR, exist_ok=True)

clients = {}          # username -> socket
groups = {}           # group -> set(usernames)
lock = threading.Lock()


def send_json(sock, obj):
    data = json.dumps(obj).encode()
    header = f"{len(data):<{HEADER_LEN}}".encode()
    sock.sendall(header + data)


def recv_json(sock):
    header = sock.recv(HEADER_LEN)
    if not header:
        return None
    size = int(header.decode().strip())
    data = b""
    while len(data) < size:
        data += sock.recv(size - len(data))
    return json.loads(data.decode())


def recv_exact(sock, size):
    data = b""
    while len(data) < size:
        data += sock.recv(size - len(data))
    return data


def broadcast(obj, exclude=None):
    with lock:
        for u, s in clients.items():
            if u != exclude:
                send_json(s, obj)

def broadcast_group_update(group_name):
    members = list(groups.get(group_name, []))
    for u in members:
        if u in clients:
            send_json(clients[u], {
                "type": "group_update",
                "group": group_name,
                "members": members
            })

def broadcast_group_system(group, text):
    for u in groups.get(group, []):
        if u in clients:
            send_json(clients[u], {
                "type": "group_system",
                "group": group,
                "text": text
            })


def handle_client(sock, addr):
    username = None
    try:
        # ---------- LOGIN ----------
        auth = recv_json(sock)
        if not auth or auth["type"] != "login":
            sock.close()
            return

        username = auth["username"]

        with lock:
            if username in clients:
                send_json(sock, {"status": "error", "msg": "Already logged in"})
                sock.close()
                return
            clients[username] = sock

        send_json(sock, {"status": "ok"})
        broadcast({"type": "system", "text": f"{username} joined"}, username)

        # ---------- MAIN LOOP ----------
        while True:
            obj = recv_json(sock)
            if not obj:
                break

            t = obj["type"]

            # GLOBAL CHAT
            if t == "chat":
                broadcast({
                    "type": "chat",
                    "from": username,
                    "text": obj["text"]
                }, exclude=username)

            # PRIVATE MESSAGE
            elif t == "pm":
                with lock:
                    if obj["to"] in clients:
                        send_json(clients[obj["to"]], {
                            "type": "pm",
                            "from": username,
                            "text": obj["text"]
                        })

            # USER LIST
            elif t == "list_users":
                with lock:
                    send_json(sock, {
                        "type": "list_users",
                        "users": list(clients.keys())
                    })

            # FILE LIST
            elif t == "list_files":
                files = [
                    f for f in os.listdir(UPLOAD_DIR)
                    if os.path.isfile(os.path.join(UPLOAD_DIR, f))
                ]
                send_json(sock, {
                    "type": "list_files",
                    "files": files
                })

            # GROUP CREATE
            elif t == "create_group":
                members = set(obj.get("members", []))
                members.add(username)
                groups[obj["group"]] = members

                for m in members:
                    if m in clients:
                        send_json(clients[m], {
                            "type": "new_group",
                            "group": obj["group"],
                            "members": list(members)
                        })
                broadcast_group_update(obj["group"])
            # GROUP CHAT
            elif t == "group_msg":
                group = obj["group"]
                for u in groups.get(group, []):
                    if u in clients:
                        send_json(clients[u], {
                            "type": "group_msg",
                            "group": group,
                            "from": username,
                            "text": obj["text"]
                        })
            elif t == "leave_group":
              group = obj["group"]

              with lock:
                 if group in groups and username in groups[group]:
                     groups[group].remove(username)

                     broadcast_group_system(group, f"{username} left the group")
                     broadcast_group_update(group)
            # notify remaining members
                    #for u in groups[group]:
                     # if u in clients:
                       #  send_json(clients[u], {
                        #"type": "group_system",
                        #"group": group,
                        #"text": f"{username} left the group"
                   # })

            # send updated member list
                     for u in groups[group]:
                          if u in clients:
                             send_json(clients[u], {
                        "type": "group_update",
                        "group": group,
                        "members": list(groups[group])
                    })

            # optional: delete empty group
                          if not groups[group]:
                           del groups[group]

    # confirm to leaver
                          send_json(sock, {
                "type": "leave_group_ok",
        "group": group
    })


            # FILE MESSAGE (SEND META ONLY)
            elif t == "file_msg":
                payload = {
                    "type": "file_msg",
                    "from": username,
                    "filename": obj["filename"],
                    "filesize": obj["filesize"]
                }

                # PRIVATE FILE
                if "to" in obj and obj["to"] in clients:
                    payload["to"] = obj["to"]
                    send_json(clients[obj["to"]], payload)

                # GROUP FILE
                elif "group" in obj:
                    payload["group"] = obj["group"]
                    for u in groups.get(obj["group"], []):
                        if u != username and u in clients:
                            send_json(clients[u], payload)

                # GLOBAL FILE
                else:
                    broadcast(payload, exclude=username)

            # FILE UPLOAD
            elif t == "file_upload":
                  CHUNK_SIZE = 4096
                  remaining = obj["filesize"]
                  path = os.path.join(UPLOAD_DIR, obj["filename"])

                  with open(path, "wb") as f:
                   while remaining > 0:
                    chunk_size = min(CHUNK_SIZE, remaining)
                    chunk = sock.recv(chunk_size)
                    if not chunk:
                        break
                    f.write(chunk)
                    remaining -= len(chunk)
            # FILE DOWNLOAD
            elif t == "file_download_request":
                path = os.path.join(UPLOAD_DIR, obj["filename"])
                if os.path.exists(path):
                    size = os.path.getsize(path)
                    send_json(sock, {
                        "type": "file_download",
                        "filename": obj["filename"],
                        "filesize": size
                    })
                    CHUNK_SIZE = 4096
                with open(path, "rb") as f:
                 while True:
                        chunk = f.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        sock.sendall(chunk)

    except Exception as e:
        print(f"Error handling {username}: {e}")

    finally:
        if username:
            with lock:
                clients.pop(username, None)
              #  for name,g in groups.items():
                   #if username in g:
                for group_name, members in list(groups.items()):
                    if username in members:
                       members.remove(username)
                      # g.remove(username)
                       broadcast_group_system(group_name, f"{username} left the group")
                       broadcast_group_update(group_name)
                #for g in groups.values():
                  # g.discard(username)
                       if not members:
                           del groups[group_name]
            #broadcast_group_system(group_name, f"{username} left the group")
            broadcast({"type": "system", "text": f"{username} left"})
        sock.close()


def start_server():
    s = socket.socket()
    s.bind((HOST, PORT))
    s.listen(50)
    print("Server listening on port", PORT)

    while True:
        c, a = s.accept()
        threading.Thread(
            target=handle_client,
            args=(c, a),
            daemon=True
        ).start()


if __name__ == "__main__":
    start_server()
