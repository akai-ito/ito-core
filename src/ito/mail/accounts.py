from ito.capabilities.device import DeviceFlow
from ito.mail.imap import Servers
from ito.mail.store import Account

_servers = {
    "icloud": ("imap.mail.me.com", "smtp.mail.me.com"),
    "gmail": ("imap.gmail.com", "smtp.gmail.com"),
    "outlook": ("outlook.office365.com", "smtp-mail.outlook.com"),
}


def outlook_flow(microsoft: str) -> DeviceFlow:
    # Why: Ito's own Microsoft app (a public client), asking only to read and send mail as them.
    return DeviceFlow(
        device_url=f"{microsoft}/devicecode",
        token_url=f"{microsoft}/token",
        client_id="8aa28949-aa33-43b1-a44b-c4f6936ea9fe",
        scope="https://outlook.office.com/IMAP.AccessAsUser.All "
        "https://outlook.office.com/SMTP.Send offline_access",
    )


def account_for(provider: str, values: dict[str, str]) -> Account:
    address = values.get("apple_id") or values.get("address") or ""
    imap, smtp = _servers[provider]
    signed = provider == "outlook"
    return Account(
        id=provider,
        provider=provider,
        address=address.lower(),
        name=values.get("name") or None,
        aliases=(),
        servers=Servers(
            imap_host=imap,
            smtp_host=smtp,
            username=address,
            password="" if signed else values["app_password"],
            auth="xoauth2" if signed else "password",
            token=values.get("token") if signed else None,
        ),
        watermark=0,
        last_mail_at=None,
    )
