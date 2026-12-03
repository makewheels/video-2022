from dataclasses import dataclass, replace

from video_serverless.business.users import Users
from video_serverless.ports.users import UserSnapshot


@dataclass(frozen=True)
class OpenAPIUsers:
    users: Users

    def public(self, user_id: str) -> UserSnapshot | None:
        return self.users.public_by_id(user_id)

    def current(self, user_id: str) -> UserSnapshot | None:
        user = self.users.public_by_id(user_id)
        if user is None or user.phone is None:
            return user
        # Java String.length and substring count UTF-16 code units.
        phone = user.phone.encode("utf-16-le", errors="surrogatepass")
        if len(phone) < 14:
            return user
        masked = (phone[:6] + "****".encode("utf-16-le") + phone[-8:]).decode("utf-16-le", errors="surrogatepass")
        return replace(user, phone=masked)
