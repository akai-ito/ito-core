from ito.mail.imap import Servers
from ito.mail.store import Account

_servers = {
    "icloud": ("imap.mail.me.com", "smtp.mail.me.com"),
    "gmail": ("imap.gmail.com", "smtp.gmail.com"),
}


def account_for(provider: str, values: dict[str, str]) -> Account:
    address = values.get("apple_id") or values.get("address") or ""
    imap, smtp = _servers[provider]
    return Account(
        id=provider,
        provider=provider,
        address=address.lower(),
        name=values.get("name") or None,
        aliases=(),
        servers=Servers(
            imap_host=imap, smtp_host=smtp, username=address, password=values["app_password"]
        ),
        watermark=0,
        last_mail_at=None,
    )
