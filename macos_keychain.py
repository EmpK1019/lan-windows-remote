"""Store saved peer access passwords in the user's macOS login keychain."""

import Security as Sec


class KeychainVault:
    service = "LAN Remote · 设备访问密码"

    @classmethod
    def _query(cls, device_id: str) -> dict:
        if not device_id or len(device_id) > 64 or not all(c.isalnum() or c in "-_" for c in device_id):
            raise ValueError("设备标识无效")
        return {
            Sec.kSecClass: Sec.kSecClassGenericPassword,
            Sec.kSecAttrService: cls.service,
            Sec.kSecAttrAccount: device_id,
        }

    @staticmethod
    def _check(status: int) -> None:
        if status != Sec.errSecSuccess:
            raise OSError(f"无法访问登录钥匙串（{status}）")

    def has_secret(self, kind: str, device_id: str) -> bool:
        if kind != "access":
            return False
        status, _ = Sec.SecItemCopyMatching(self._query(device_id), None)
        if status == Sec.errSecItemNotFound:
            return False
        self._check(status)
        return True

    def get_secret(self, kind: str, device_id: str) -> str:
        if kind != "access":
            return ""
        query = {**self._query(device_id), Sec.kSecReturnData: True}
        status, data = Sec.SecItemCopyMatching(query, None)
        if status == Sec.errSecItemNotFound:
            return ""
        self._check(status)
        return bytes(data).decode("utf-8")

    def set_secret(self, kind: str, device_id: str, secret: str, device_name: str = "") -> None:
        if kind != "access" or not 1 <= len(secret) <= 512:
            raise ValueError("只支持保存设备访问密码")
        query = self._query(device_id)
        values = {Sec.kSecValueData: secret.encode("utf-8"), Sec.kSecAttrLabel: f"LAN Remote · {device_name[:128] or device_id}"}
        status, _ = Sec.SecItemAdd({**query, **values}, None)
        if status == Sec.errSecDuplicateItem:
            status = Sec.SecItemUpdate(query, values)
        self._check(status)

    def remove_secret(self, kind: str, device_id: str) -> None:
        if kind == "access":
            status = Sec.SecItemDelete(self._query(device_id))
            if status != Sec.errSecItemNotFound:
                self._check(status)
