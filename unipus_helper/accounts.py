"""软件内保存的 U校园 账号（只存账号、密码和备注），供账号管理页选择登录。

数据放在用户数据目录（%LOCALAPPDATA%/UnipusAI-Helper/accounts.json），重新打包不会丢失。
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

from .paths import app_data_dir

ACCOUNTS_FILE = "accounts.json"


def default_accounts_path() -> Path:
    return app_data_dir(ACCOUNTS_FILE)


def mask_username(username: str) -> str:
    username = str(username or "")
    if len(username) > 7:
        return f"{username[:3]}••••{username[-4:]}"
    if len(username) > 2:
        return f"{username[0]}••••{username[-1]}"
    return username


class AccountStore:
    """线程安全的账号列表；每次修改立即原子写回文件。"""

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._accounts: list[dict] = []
        self._legacy_imported = False
        self._load()

    # ---- 读写 -------------------------------------------------------------
    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        accounts = []
        for item in data.get("accounts") or []:
            if not isinstance(item, dict):
                continue
            username = str(item.get("username") or "").strip()
            if not username:
                continue
            accounts.append({
                "id": str(item.get("id") or uuid.uuid4().hex),
                "username": username,
                "password": str(item.get("password") or ""),
                "label": str(item.get("label") or "").strip(),
                "last_login": item.get("last_login") if isinstance(item.get("last_login"), (int, float)) else None,
            })
        self._accounts = accounts
        self._legacy_imported = bool(data.get("legacy_imported"))

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.path.with_name(self.path.name + ".tmp")
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump({"version": 1, "legacy_imported": self._legacy_imported,
                       "accounts": self._accounts}, handle, ensure_ascii=False, indent=2)
        os.replace(temp_path, self.path)

    # ---- 查询 -------------------------------------------------------------
    def accounts(self) -> list[dict]:
        with self._lock:
            return [dict(item) for item in self._accounts]

    def get(self, account_id: str) -> Optional[dict]:
        with self._lock:
            for item in self._accounts:
                if item["id"] == account_id:
                    return dict(item)
        return None

    def find_by_username(self, username: str) -> Optional[dict]:
        key = str(username or "").strip().casefold()
        with self._lock:
            for item in self._accounts:
                if item["username"].casefold() == key:
                    return dict(item)
        return None

    # ---- 修改 -------------------------------------------------------------
    @staticmethod
    def _clean(username, password, label):
        username = str(username or "").strip()
        password = str(password or "")
        label = str(label or "").strip()
        if not username:
            raise ValueError("请填写账号")
        if len(label) > 40:
            raise ValueError("备注不能超过 40 个字")
        return username, password, label

    def add(self, username, password, label="") -> dict:
        username, password, label = self._clean(username, password, label)
        if not password:
            raise ValueError("请填写密码")
        with self._lock:
            if self.find_by_username(username):
                raise ValueError("该账号已保存，可直接编辑")
            account = {"id": uuid.uuid4().hex, "username": username, "password": password,
                       "label": label, "last_login": None}
            self._accounts.append(account)
            self._save()
            return dict(account)

    def update(self, account_id, username, password, label="") -> dict:
        """password 留空表示不修改密码。"""
        username, password, label = self._clean(username, password, label)
        with self._lock:
            account = next((item for item in self._accounts if item["id"] == account_id), None)
            if account is None:
                raise ValueError("账号不存在，可能已被删除")
            duplicate = self.find_by_username(username)
            if duplicate and duplicate["id"] != account_id:
                raise ValueError("已有相同账号")
            account["username"] = username
            account["label"] = label
            if password:
                account["password"] = password
            self._save()
            return dict(account)

    def remove(self, account_id) -> bool:
        with self._lock:
            before = len(self._accounts)
            self._accounts = [item for item in self._accounts if item["id"] != account_id]
            if len(self._accounts) == before:
                return False
            self._save()
            return True

    def mark_login(self, account_id, when: Optional[float] = None) -> None:
        with self._lock:
            for item in self._accounts:
                if item["id"] == account_id:
                    item["last_login"] = time.time() if when is None else when
                    self._save()
                    return

    def import_legacy(self, username, password) -> Optional[dict]:
        """把旧版 config.json 里的账号导入一次；之后即使用户删掉该账号也不再重复导入。"""
        with self._lock:
            if self._legacy_imported:
                return None
            self._legacy_imported = True
            username = str(username or "").strip()
            imported = None
            if username and password and not self.find_by_username(username):
                imported = {"id": uuid.uuid4().hex, "username": username, "password": str(password),
                            "label": "", "last_login": None}
                self._accounts.append(imported)
            try:
                self._save()
            except OSError:
                pass
            return dict(imported) if imported else None
