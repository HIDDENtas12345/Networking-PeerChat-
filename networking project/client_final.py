import sys
import os
import json
import socket
from PySide6 import QtWidgets,QtCore
from PySide6.QtCore import QThread, Signal, Slot
from PySide6.QtWidgets import QPushButton, QInputDialog, QTextEdit

HEADER_LEN = 10
SERVER = ("10.44.24.232", 5000)
#SERVER = ("10.44.24.138", 5000)
PRIMARY_COLOR = "#1877F2" 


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


class Receiver(QThread):
    received = Signal(dict)

    def __init__(self, sock):
        super().__init__()
        self.sock = sock
        self.running = True

    def run(self):
        while self.running:
            obj = recv_json(self.sock)
            if obj:
                self.received.emit(obj)

    def stop(self):
        self.running = False


class Login(QtWidgets.QDialog):
    def __init__(self, sock):
        super().__init__()
        self.sock = sock
        self.username = None
        self.setWindowTitle("Login")

        layout = QtWidgets.QVBoxLayout(self)
        self.user = QtWidgets.QLineEdit()
        self.user.setPlaceholderText("Username")
        self.pw = QtWidgets.QLineEdit()
        self.pw.setPlaceholderText("Password")
        self.pw.setEchoMode(QtWidgets.QLineEdit.Password)
        btn = QPushButton("Login")
        btn.setStyleSheet(f"background-color:{PRIMARY_COLOR}; color:white; font-weight:bold;")
        btn.clicked.connect(self.login)
        self.msg = QtWidgets.QLabel("")
        self.msg.setStyleSheet("color:red")

        layout.addWidget(self.user)
        layout.addWidget(self.pw)
        layout.addWidget(btn)
        layout.addWidget(self.msg)

    def login(self):
        send_json(self.sock, {
            "type": "login",
            "username": self.user.text(),
            "password": self.pw.text()
        })
        resp = recv_json(self.sock)
        if resp and resp["status"] == "ok":
            self.username = self.user.text()
            self.accept()
        else:
            self.msg.setText(resp.get("msg", "Login failed"))


class Messenger(QtWidgets.QMainWindow):
    def __init__(self, sock, username):
        super().__init__()
        self.sock = sock
        self.username = username
        self.setWindowTitle(f"PeerChat - {username}")
        self.msg_id = 0
        self.pending = {}
        self.id_to_chat = {} 
        self.joined_groups = set()
        self.group_members = {}
        self.resize(1000, 600)

        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        layout = QtWidgets.QHBoxLayout(central)

        # ---------------- LEFT PANEL ----------------
        self.users = QtWidgets.QListWidget()
        self.groups = QtWidgets.QListWidget()
        self.global_item = QtWidgets.QListWidget()
        self.server_item = QtWidgets.QListWidget()
        self.downloads = QtWidgets.QListWidget()

        btn_refresh = QPushButton("Refresh Users")
        btn_refresh.setStyleSheet(f"background-color:{PRIMARY_COLOR}; color:white;")
        btn_group = QPushButton("Create Group")
        btn_group.setStyleSheet(f"background-color:{PRIMARY_COLOR}; color:white;")
        btn_leave_group = QPushButton("Leave Group")
        btn_leave_group.setStyleSheet("background-color:#E53935; color:white;")

        btn_upload = QPushButton("Upload")
        btn_download = QPushButton("Downloads")

        left = QtWidgets.QVBoxLayout()
        left.addWidget(QtWidgets.QLabel("Global Chat"))
        left.addWidget(self.global_item)
        left.addWidget(QtWidgets.QLabel("Active Users"))
        left.addWidget(self.users)
        left.addWidget(btn_refresh)
        left.addWidget(QtWidgets.QLabel("Groups"))
        left.addWidget(self.groups)
        left.addWidget(btn_group)
        left.addWidget(btn_leave_group)
        left.addWidget(btn_upload)
        left.addWidget(btn_download)
        left.addStretch()

        # ---------------- RIGHT PANEL ----------------
        right = QtWidgets.QVBoxLayout()
        self.chat_pages = {}  # (TYPE, NAME) -> list of messages
        self.current_chat = ("GLOBAL", "global")

        self.chat_view = QTextEdit()
        self.chat_view.setReadOnly(True)
        self.chat_view.setStyleSheet("background-color:black; color:white; border-radius:5px; padding:5px;")
        self.chat_input = QtWidgets.QLineEdit()
        self.chat_input.setPlaceholderText("Type a message...")
        self.chat_input.setStyleSheet("border-radius:5px; padding:5px;")

        self.btn_send = QPushButton("Send")
        self.btn_send.setStyleSheet(f"background-color:{PRIMARY_COLOR}; color:white; font-weight:bold;")
        self.btn_file = QPushButton("Send File")
        self.btn_file.setStyleSheet("background-color:#4CAF50; color:white; font-weight:bold;")

        chat_bottom = QtWidgets.QHBoxLayout()
        chat_bottom.addWidget(self.chat_input)
        chat_bottom.addWidget(self.btn_send)
        chat_bottom.addWidget(self.btn_file)

        right.addWidget(self.chat_view)
        right.addLayout(chat_bottom)

        layout.addLayout(left, 1)
        layout.addLayout(right, 3)

        # ---------------- BUTTON CONNECTIONS ----------------
        btn_refresh.clicked.connect(self.refresh_users)
        btn_group.clicked.connect(self.create_group)
        btn_leave_group.clicked.connect(self.leave_group_menu)
        btn_upload.clicked.connect(self.send_file)
        btn_download.clicked.connect(self.download)
        self.global_item.itemDoubleClicked.connect(lambda _: self.open_chat("GLOBAL", "global"))
        self.server_item.itemDoubleClicked.connect(lambda _: self.open_chat("SERVER", "server"))
        self.users.itemDoubleClicked.connect(lambda i: self.open_chat("USER", i.text()))
        self.groups.itemDoubleClicked.connect(lambda i: self.open_chat("GROUP", i.text()))
        self.btn_send.clicked.connect(self.send_current_message)
        self.btn_file.clicked.connect(self.send_file)
        self.chat_input.returnPressed.connect(self.send_current_message)
        # ---------------- DOWNLOAD CLICK ----------------
        self.downloads.itemDoubleClicked.connect(
          lambda item: send_json(self.sock, {
                "type": "file_download_request",
                "filename": item.text()
            })
        )

        # ---------------- RECEIVER THREAD ----------------
        self.receiver = Receiver(self.sock)
        self.receiver.received.connect(self.handle)
        self.receiver.start()
        self.add_global_chat_item()
        self.add_server_chat_item()
        self.refresh_users()

    # ---------------- ACTIONS ----------------
    def refresh_users(self):
        send_json(self.sock, {"type": "list_users"})

    def add_global_chat_item(self):
        if self.global_item.count() == 0:
            self.global_item.addItem("Global Chat")

    def add_server_chat_item(self):
        if self.server_item.count() == 0:
            self.server_item.addItem("Server Chat")

    def create_group(self):
        g, ok = QInputDialog.getText(self, "Group", "Group name:")
        if not ok or not g:
            return
        members, ok2 = QInputDialog.getText(self, "Group Members", "Enter usernames (comma-separated):")
        if not ok2:
            return
        member_list = [m.strip() for m in members.split(",") if m.strip()]
        if self.username not in member_list:
            member_list.append(self.username)
        send_json(self.sock, {"type": "create_group", "group": g, "members": member_list})
        self.groups.addItem(g)

        # fetch previous messages for this group
        send_json(self.sock, {"type": "fetch_group_messages", "group": g})

    def open_chat(self, typ, name):
        self.current_chat = (typ, name)
        self.chat_view.clear()
        key = (typ, name)
        if key not in self.chat_pages:
            self.chat_pages[key] = []

        # display previous messages (support stored tuples with optional msg_id)
        for item in self.chat_pages[key]:
            sender, text, is_me = item[:3]
            self._display_message(sender, text, is_me)
            send_json(self.sock, {
        "type": "read_receipt",
        "chat_type": typ,
        "chat_name": name
    })

    def send_current_message(self):
        text = self.chat_input.text().strip()
        if not text or not self.current_chat:
            return
        self.chat_input.clear()
        typ, name = self.current_chat
        if typ == "USER":
    # generate sequential message id
            self.msg_id += 1
            mid = self.msg_id

    # send message with ID
            send_json(self.sock, {
        "type": "pm",
        "to": name,
        "text": text,
        "msg_id": mid
        })

    # save pending state
            self.pending[mid] = "sent"
            self.id_to_chat[mid] = ("USER", name)

    # show visually as pending
            self._store_and_display(self.username, f"{text} ✓", True, mid)

        elif typ == "GROUP":
         self.msg_id += 1
         mid = self.msg_id

    # send group message with msg_id
         send_json(self.sock, {
        "type": "group_msg",
        "group": name,
        "text": text,
        "msg_id": mid
    })

    # store locally immediately (sender sees it)
        # self._store_and_display(self.username, text, True, mid)

        elif typ == "GLOBAL":
            send_json(self.sock, {"type": "chat", "text": text})
            self._store_and_display(self.username, text, is_me=True)
        #elif typ == "SERVER":
           # send_json(self.sock, {"type": "server_msg", "text": text})
           # self._store_and_display(self.username, text)

    def _store_and_display(self, sender, text, is_me, msg_id=None):
        key = self.current_chat
        self.chat_pages[key].append((sender, text, is_me, msg_id))
        self._display_message(sender, text, is_me)

    def _display_message(self, sender, text, is_me):
        is_me = sender == self.username
        if is_me:
            self.chat_view.append(f'<div style="background-color:{PRIMARY_COLOR}; color:white; padding:5px; border-radius:8px; margin:2px 50px 2px 2px; text-align:right;">{text}</div>')
        else:
            self.chat_view.append(f'<div style="background-color:#555; color:white; padding:5px; border-radius:8px; margin:2px 2px 2px 50px; text-align:left;"><b>{sender}:</b> {text}</div>')
    def display_file_message(self, sender, filename, size, is_me):
         align = "right" if is_me else "left"
         margin = "5px 60px 5px 5px" if is_me else "5px 5px 5px 60px"
         bg = PRIMARY_COLOR if is_me else "#444"

         self.chat_view.append(f'''
          <div style="
        background-color:{bg};
        color:white;
        padding:8px;
        border-radius:10px;
        margin:{margin};
        text-align:{align};
    ">
        📎 <b>{filename}</b><br>
        {size//1024} KB
    </div>
    ''')
    def _refresh_ticks(self):
      html = self.chat_view.toHtml()

      for mid, status in self.pending.items():
        if status == "delivered":
            html = html.replace("✓", "✓✓")
        elif status == "read":
            html = html.replace("✓✓", '<span style="color:#1E90FF;">✓✓</span>')

        self.chat_view.setHtml(html)


    def send_file(self):
     path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Select File")
     if not path or not self.current_chat:
        return

     filename = os.path.basename(path)
     size = os.path.getsize(path)
     CHUNK_SIZE = 4096
    # 1️⃣ upload file bytes to server
     send_json(self.sock, {
        "type": "file_upload",
        "filename": filename,
        "filesize": size
    })
    # 4 KB per chunk (you can increase to 64 KB or more)

# 1️⃣ send metadata first
# 2️⃣ send file in chunks
     with open(path, "rb") as f:
      while True:
            chunk = f.read(CHUNK_SIZE)
            if not chunk:
                break
            self.sock.sendall(chunk)

    # 2️⃣ send file-message info
     typ, name = self.current_chat

     msg = {
        "type": "file_msg",
        "filename": filename,
        "filesize": size
    }

     if typ == "USER":
        msg["to"] = name
     elif typ == "GROUP":
        msg["group"] = name
     else:
        msg["scope"] = "global"

     send_json(self.sock, msg)

    # show on sender side
     self.display_file_message("Me", filename, size, is_me=True)


    def download(self):
    # ask server for file list
     send_json(self.sock, {"type": "list_files"})
    def closeEvent(self, event):
      try:
        self.receiver.stop()
        self.sock.close()
      except:
        pass
      event.accept()

    def leave_group_menu(self):
      if not self.joined_groups:
        QtWidgets.QMessageBox.information(self, "Leave Group", "You are not in any groups.")
        return

      group, ok = QtWidgets.QInputDialog.getItem(
         self,
        "Leave Group",
        "Select a group to leave:",
        list(self.joined_groups),
        0,
        False
    )

      if ok and group:
         send_json(self.sock, {
            "type": "leave_group",
            "group": group
        })

    @Slot(dict)
    def handle(self, obj):
      t = obj.get("type")

    # ---------------- SYSTEM MESSAGE ----------------
      if t == "system":
        key = ("GLOBAL", "global")
        if key not in self.chat_pages:
            self.chat_pages[key] = []
        self.chat_pages[key].append(("SYSTEM", obj["text"], False))

        if self.current_chat == key:
            self._display_message("SYSTEM", obj["text"], False)

    # ---------------- PRIVATE MESSAGE ----------------
      elif t == "pm":
        sender = obj["from"]
        key = ("USER", sender)

        if key not in self.chat_pages:
            self.chat_pages[key] = []

        self.chat_pages[key].append((sender, obj["text"], False))

        if self.current_chat == key:
            self._display_message(sender, obj["text"], False)

    # ---------------- NEW GROUP CREATED ----------------
      elif t == "new_group":
        g = obj["group"]
        if g not in [self.groups.item(i).text() for i in range(self.groups.count())]:
            self.groups.addItem(g)
        key = ("GROUP", g)
        if key not in self.chat_pages:
         self.chat_pages[key] = []

        self.joined_groups.add(g)

    # ---------------- GROUP MESSAGE ----------------
      elif t == "group_msg":
        sender = obj["from"]
        group = obj["group"]
        text = obj["text"]
        msg_id = obj.get("msg_id")
        key = ("GROUP", group)

        if key not in self.chat_pages:
            self.chat_pages[key] = []
        is_me = sender == self.username
        self._store_and_display(sender, text, is_me, msg_id)
       # self.chat_pages[key].append((sender, obj["text"], is_me))

       # if self.current_chat == key:
            #self._display_message(sender, obj["text"], is_me)
      elif t == "leave_group_ok":
        group = obj["group"]
    # remove from UI list
        if group in self.joined_groups:
           self.joined_groups.remove(group)
           items = self.groups.findItems(group, QtCore.Qt.MatchExactly)
           for it in items:
              self.groups.takeItem(self.groups.row(it))
           QtWidgets.QMessageBox.information(self, "Leave Group", f"You left the group: {group}")
       # print(f"You left group {group}")

      elif t == "group_system":
         # print(f"[{obj['group']}] SYSTEM: {obj['text']}")
          group = obj["group"]
          key = ("GROUP", group)
    
          if key not in self.chat_pages:
           self.chat_pages[key] = []

    # store the message
          self.chat_pages[key].append(("SYSTEM", obj["text"], False))

    # display in chat window if currently open
          if self.current_chat == key:
             self._display_message("SYSTEM", obj["text"], False)

      elif t == "group_update":
           self.group_members[obj["group"]] = obj["members"]
           if self.username in obj["members"]:
             self.joined_groups.add(obj["group"])
           else:
            self.joined_groups.discard(obj["group"])

    # ---------------- GLOBAL CHAT ----------------
      elif t == "chat":
        sender = obj["from"]
        key = ("GLOBAL", "global")

        if key not in self.chat_pages:
            self.chat_pages[key] = []

        self.chat_pages[key].append((sender, obj["text"], sender == self.username))

        if self.current_chat == key:
            self._display_message(sender, obj["text"], sender == self.username)

    # ---------------- SERVER CHAT ----------------
      elif t == "server_msg":
        key = ("SERVER", "server")
        if key not in self.chat_pages:
            self.chat_pages[key] = []
        self.chat_pages[key].append((obj["from"], obj["text"], False))

        if self.current_chat == key:
            self._display_message(obj["from"], obj["text"], False)
      elif t == "ack":
        mid = obj["msg_id"]
        self.pending[mid] = "delivered"

        self._refresh_ticks()

      elif t == "read":
       mid = obj["msg_id"]
       self.pending[mid] = "read"

       self._refresh_ticks()

    # ---------------- FILE MESSAGE ----------------
      elif t == "file_msg":
        sender = obj["from"]
        is_me = sender == self.username

        if "group" in obj:
            key = ("GROUP", obj["group"])
        elif "to" in obj:
            key = ("USER", sender)
        else:
            key = ("GLOBAL", "global")

        if key not in self.chat_pages:
            self.chat_pages[key] = []

        self.chat_pages[key].append((sender, f"[FILE] {obj['filename']}", is_me))

        # add to downloads list
        self.downloads.addItem(obj["filename"])

        if self.current_chat == key:
            self.display_file_message(sender, obj["filename"], obj["filesize"], is_me)

    # ---------------- UPDATE USER LIST ----------------
      elif t == "list_users":
        self.users.clear()
        self.users.addItems([u for u in obj["users"] if u != self.username])
           # ---------------- LIST FILES ----------------
      elif t == "list_files":
        self.server_files = obj.get("files", [])

        if not self.server_files:
            QtWidgets.QMessageBox.information(
                self, "Downloads", "No files available on server."
            )
            return

        file, ok = QtWidgets.QInputDialog.getItem(
            self,
            "Download",
            "Select file:",
            self.server_files,
            0,
            False
        )

        if ok:
            send_json(self.sock, {
                "type": "file_download_request",
                "from": self.username,
                "filename": file
            })

    # ---------------- FILE DOWNLOAD ----------------
      elif t == "file_download":
          name = obj["filename"]
          size = obj["filesize"]

          CHUNK_SIZE = 4096
          remaining = size
          with open(f"download_{os.name}", "wb") as f:
               while remaining > 0:
                  chunk = self.sock.recv(min(CHUNK_SIZE, remaining))
                  if not chunk:
                    break
                  f.write(chunk)
                  remaining -= len(chunk)


          QtWidgets.QMessageBox.information(
              self, "Done", f"{name} downloaded successfully"
        )
      elif t == "group_system":
        group = obj["group"]
        key = ("GROUP", group)

        if key not in self.chat_pages:
           self.chat_pages[key] = []

        self.chat_pages[key].append(("SYSTEM", obj["text"], False))
 
        if self.current_chat == key:
          self._display_message("SYSTEM", obj["text"], False)




def main():
    app = QtWidgets.QApplication(sys.argv)
    sock = socket.socket()
    sock.connect(SERVER)
    login = Login(sock)
    if login.exec() != QtWidgets.QDialog.Accepted:
        return
    win = Messenger(sock, login.username)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
