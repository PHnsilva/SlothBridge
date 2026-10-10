import hashlib
import hmac
import json
import secrets

from cryptography.fernet import Fernet


class Vault:
    def __init__(self, key: str):
        self.fernet = Fernet(key.encode())

    def encrypt(self, value: dict) -> str:
        return self.fernet.encrypt(json.dumps(value).encode()).decode()

    def decrypt(self, value: str) -> dict:
        return json.loads(self.fernet.decrypt(value.encode()))


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def authenticate(key: str, configured: dict):
    for candidate, principal in configured.items():
        if hmac.compare_digest(digest(key), digest(candidate)):
            return principal
    return None


def generate_keys():
    print("TOKEN_ENCRYPTION_KEY=" + Fernet.generate_key().decode())
    print("API key=" + secrets.token_urlsafe(32))


if __name__ == "__main__":
    generate_keys()
