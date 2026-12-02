from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from video_serverless.ports.developer_accounts import BCrypt, Developer, DeveloperStore, DuplicateEmail, TokenCodec


class AccountError(ValueError):
    pass


@dataclass(frozen=True)
class DeveloperAccounts:
    store: DeveloperStore
    tokens: TokenCodec
    bcrypt: BCrypt
    clock: Callable[[], datetime]
    new_id: Callable[[], str]

    def register(self, email, password, name, company):
        if self.store.by_email(email) is not None:
            raise DuplicateEmail()
        if password is None:
            raise AccountError()
        salt = self.bcrypt.gensalt(rounds=10, prefix=b"2a")
        encoded = self.bcrypt.hashpw(password.encode()[:72], salt).decode("ascii")
        self.store.insert(Developer(self.new_id(), email, encoded, name, company, "active", self.clock()))
        return self.login(email, password)

    def login(self, email, password):
        account = self.store.by_email(email)
        if account is None or account.status != "active":
            raise AccountError()
        if password is None or not self.bcrypt.checkpw(password.encode()[:72], account.password_hash.encode()):
            raise AccountError()
        return {"token": self.tokens.issue(account, int(self.clock().timestamp())), "developerId": account.id,
                "email": account.email, "name": account.name}
