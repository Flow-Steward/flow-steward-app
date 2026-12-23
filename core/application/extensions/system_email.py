"""System email, sent through an installed email notification extension.

Flow Steward has no mail transport of its own. When an administrator connects
an email notification extension (one whose deliveries address a recipient, such
as an SMTP extension), the platform's own messages -- a password reset link, an
email-change verification, a welcome note -- go out through that connection.
Without one there is no system email: the sign-in page hides "Forgot
password?", and an administrator resets passwords instead.

The connection used is the one a platform administrator chose and confirmed
in Settings -> Email (``system_email_sender``); nothing else is ever used.

Every send returns ``{"ok": bool, "reason": str}``; ``reason`` is ``sent``,
``disabled_or_unconfigured`` (no confirmed sender), ``invalid_recipient``,
``system_sender_changed`` (the sender changed while the message was built) or
``send_failed``.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

_FALLBACK_LOCALE = "en"

#: Subject and plain-text body for each system message, per locale.
_MESSAGES: dict[str, dict[str, tuple[str, str]]] = {
    "en": {
        "password_reset": (
            "Password reset",
            "Hi {username},\n\n"
            "A password reset was requested for your account.\n"
            "This link is valid for {expires_in_minutes} minutes.\n\n"
            "{reset_url}\n\n"
            "If you did not request this, you can safely ignore this email.",
        ),
        "email_change_verification": (
            "Verify your new sign-in email",
            "Hi {display_name},\n\n"
            "We received a request to change your sign-in email to {new_email}.\n\n"
            "Open this link to verify the new email address:\n"
            "{verification_url}\n\n"
            "This link expires in {expires_in_minutes} minutes.\n"
            "Your current sign-in email will keep working until you verify the new address.\n\n"
            "If you did not request this change, you can ignore this email.",
        ),
        "signup_notification": (
            "Welcome — your account has been created",
            "Hi {display_name},\n\n"
            "Your account has been created. You can now sign in using {email}.\n\n"
            "If you did not expect this, please contact your administrator.",
        ),
        "account_invitation": (
            "{inviter} invited you to {company}",
            "Hi,\n\n"
            "{inviter} invited you to {company} as {role}.\n\n"
            "Open this link to see the invitation and accept or decline it:\n"
            "{invitation_url}\n\n"
            "The link works once and expires in {expires_in_days} days. "
            "Sign in first, or create your sign-in if you do not have one yet.\n\n"
            "If you did not expect this invitation, you can ignore this email.",
        ),
        "account_admin_setup": (
            "Choose your password for {company}",
            "Hi,\n\n"
            "You are now an administrator of {company} in Flow Steward.\n\n"
            "Open this link to choose your password and sign in:\n"
            "{setup_url}\n\n"
            "The link works once and expires in {expires_in_days} days.\n\n"
            "If you did not expect this email, you can ignore it.",
        ),
        "email_address_in_use": (
            "Your email address was entered for another sign-in",
            "Hi,\n\n"
            "Someone asked to use {email} as the sign-in email of a Flow Steward account. "
            "This address already signs in to an account, so nothing was changed.\n\n"
            "If this was you, sign in with this address instead. "
            "If it was not, you can ignore this email.",
        ),
        "agent_connection_expiring": (
            "Your AI agent connection stops working soon",
            "Hi {display_name},\n\n"
            "Your AI agent connection {client} stops working on {end_date}.\n\n"
            "To keep it working, open AI agents in Flow Steward, choose Connect again "
            "and put the new key into {client}:\n"
            "{agents_url}\n\n"
            "If you no longer use this connection, you can ignore this email.",
        ),
        "agent_app_connection_expiring": (
            "Your AI app connection stops working soon",
            "Hi {display_name},\n\n"
            "The connection of {client} to Flow Steward stops working on {end_date}.\n\n"
            "To keep it working, connect Flow Steward again from {client}. "
            "Flow Steward asks you to allow it once more.\n\n"
            "Your AI agent connections: {agents_url}\n\n"
            "If you no longer use this connection, you can ignore this email.",
        ),
        "extension_install_request_approved": (
            "{extension} is now available in your company",
            "Hi {display_name},\n\n"
            "{extension} is now available in your company.\n\n"
            "Open it in Flow Steward:\n"
            "{extension_url}",
        ),
        "extension_install_request_declined": (
            "Your request for {extension} was declined",
            "Hi {display_name},\n\nYour request for {extension} was declined.",
        ),
        "extension_install_request_declined_with_reason": (
            "Your request for {extension} was declined",
            "Hi {display_name},\n\nYour request for {extension} was declined.\n\nReason: {reason}",
        ),
        "extension_install_requested": (
            "{company} asks to install {extension}",
            "Hi {display_name},\n\n"
            "{requester} of {company} asks to install {extension}.\n\n"
            "Install it or decline the request in Flow Steward:\n"
            "{requests_url}",
        ),
        "extension_install_requested_with_note": (
            "{company} asks to install {extension}",
            "Hi {display_name},\n\n"
            "{requester} of {company} asks to install {extension}.\n\n"
            "Note: {note}\n\n"
            "Install it or decline the request in Flow Steward:\n"
            "{requests_url}",
        ),
    },
    "lt": {
        "password_reset": (
            "Slaptažodžio atkūrimas",
            "Sveiki, {username},\n\n"
            "Gauta užklausa atkurti jūsų paskyros slaptažodį.\n"
            "Ši nuoroda galioja {expires_in_minutes} min.\n\n"
            "{reset_url}\n\n"
            "Jei neprašėte atkurti slaptažodžio, galite nepaisyti šio laiško.",
        ),
        "email_change_verification": (
            "Patvirtinkite naują prisijungimo el. pašto adresą",
            "Sveiki, {display_name},\n\n"
            "Gauta užklausa pakeisti jūsų prisijungimo el. pašto adresą į {new_email}.\n\n"
            "Atverkite šią nuorodą, kad patvirtintumėte naują adresą:\n"
            "{verification_url}\n\n"
            "Ši nuoroda galioja {expires_in_minutes} min.\n"
            "Dabartinis prisijungimo adresas veiks, kol patvirtinsite naująjį.\n\n"
            "Jei neprašėte šio pakeitimo, galite nepaisyti šio laiško.",
        ),
        "signup_notification": (
            "Sveiki atvykę — jūsų paskyra sukurta",
            "Sveiki, {display_name},\n\n"
            "Jūsų paskyra sukurta. Dabar galite prisijungti naudodami adresą {email}.\n\n"
            "Jei nesitikėjote šio laiško, susisiekite su administratoriumi.",
        ),
        "account_invitation": (
            "{inviter} pakvietė jus į {company}",
            "Sveiki,\n\n"
            "{inviter} pakvietė jus į {company}, vaidmuo: {role}.\n\n"
            "Atverkite šią nuorodą, kad pamatytumėte kvietimą ir jį priimtumėte arba atmestumėte:\n"
            "{invitation_url}\n\n"
            "Nuoroda veikia vieną kartą ir galioja {expires_in_days} d. "
            "Pirmiausia prisijunkite arba susikurkite prisijungimą, jei jo dar neturite.\n\n"
            "Jei šio kvietimo nesitikėjote, galite nepaisyti šio laiško.",
        ),
        "account_admin_setup": (
            "Pasirinkite slaptažodį: {company}",
            "Sveiki,\n\n"
            "Dabar esate {company} administratorius Flow Steward sistemoje.\n\n"
            "Atverkite šią nuorodą, kad pasirinktumėte slaptažodį ir prisijungtumėte:\n"
            "{setup_url}\n\n"
            "Nuoroda veikia vieną kartą ir galioja {expires_in_days} d.\n\n"
            "Jei šio laiško nesitikėjote, galite jo nepaisyti.",
        ),
        "email_address_in_use": (
            "Jūsų el. pašto adresas nurodytas kitam prisijungimui",
            "Sveiki,\n\n"
            "Kažkas paprašė naudoti {email} kaip Flow Steward paskyros prisijungimo el. paštą. "
            "Šiuo adresu jau prisijungiama prie paskyros, todėl niekas nepakeista.\n\n"
            "Jei tai buvote jūs, prisijunkite šiuo adresu. "
            "Jei ne, galite nepaisyti šio laiško.",
        ),
        "agent_connection_expiring": (
            "Jūsų DI agento ryšys netrukus nustos veikti",
            "Sveiki, {display_name},\n\n"
            "Jūsų DI agento ryšys {client} nustos veikti {end_date}.\n\n"
            "Kad jis veiktų toliau, Flow Steward atverkite skiltį „DI agentai“, pasirinkite "
            "„Prijungti iš naujo“ ir įrašykite naują raktą į {client}:\n"
            "{agents_url}\n\n"
            "Jei šio ryšio nebenaudojate, galite nepaisyti šio laiško.",
        ),
        "agent_app_connection_expiring": (
            "Jūsų DI programos ryšys netrukus nustos veikti",
            "Sveiki, {display_name},\n\n"
            "Programos {client} ryšys su Flow Steward nustos veikti {end_date}.\n\n"
            "Kad jis veiktų toliau, iš naujo prijunkite Flow Steward iš {client}. "
            "Flow Steward dar kartą paprašys jūsų leidimo.\n\n"
            "Jūsų DI agentų ryšiai: {agents_url}\n\n"
            "Jei šio ryšio nebenaudojate, galite nepaisyti šio laiško.",
        ),
        "extension_install_request_approved": (
            "Plėtinys {extension} dabar pasiekiamas jūsų įmonėje",
            "Sveiki, {display_name},\n\n"
            "Plėtinys {extension} dabar pasiekiamas jūsų įmonėje.\n\n"
            "Atverkite jį Flow Steward:\n"
            "{extension_url}",
        ),
        "extension_install_request_declined": (
            "Jūsų prašymas dėl plėtinio {extension} atmestas",
            "Sveiki, {display_name},\n\nJūsų prašymas dėl plėtinio {extension} atmestas.",
        ),
        "extension_install_request_declined_with_reason": (
            "Jūsų prašymas dėl plėtinio {extension} atmestas",
            "Sveiki, {display_name},\n\n"
            "Jūsų prašymas dėl plėtinio {extension} atmestas.\n\n"
            "Priežastis: {reason}",
        ),
        "extension_install_requested": (
            "{company} prašo įdiegti {extension}",
            "Sveiki, {display_name},\n\n"
            "{requester} iš {company} prašo įdiegti {extension}.\n\n"
            "Įdiekite arba atmeskite prašymą Flow Steward:\n"
            "{requests_url}",
        ),
        "extension_install_requested_with_note": (
            "{company} prašo įdiegti {extension}",
            "Sveiki, {display_name},\n\n"
            "{requester} iš {company} prašo įdiegti {extension}.\n\n"
            "Pastaba: {note}\n\n"
            "Įdiekite arba atmeskite prašymą Flow Steward:\n"
            "{requests_url}",
        ),
    },
}

_ANONYMOUS_NAME = {"en": "there", "lt": "naudotojau"}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _locale(value: Any) -> str:
    primary = _text(value).lower().replace("_", "-").split("-", 1)[0]
    return primary if primary in _MESSAGES else _FALLBACK_LOCALE


def _normalize_email(value: Any) -> str:
    text = _text(value).lower()
    local, _, domain = text.partition("@")
    if not local or not domain or "." not in domain or ".." in text:
        return ""
    return text


def render_system_email(kind: str, *, locale: str = "", **values: Any) -> tuple[str, str]:
    """Return the subject and plain-text body of one system message."""
    normalized_locale = _locale(locale)
    subject, body = _MESSAGES[normalized_locale][kind]
    anonymous = _ANONYMOUS_NAME[normalized_locale]
    filled = {key: _text(value) for key, value in values.items()}
    for name_field in ("username", "display_name"):
        filled[name_field] = filled.get(name_field) or anonymous
    # A subject is one line: a value that names a person or a company cannot add one.
    one_line = {key: " ".join(value.split()) for key, value in filled.items()}
    return subject.format(**one_line), body.format(**filled)


def _platform_store() -> Any:
    # The store that holds connections, notifications and extension installs:
    # everything finding the connection and delivering through it reads.
    from core.infrastructure.db.platform_stores import PlatformIntegrationStore

    return PlatformIntegrationStore.get_shared_instance()


def find_email_connection(bl: Any) -> tuple[dict[str, Any], str] | None:
    """The confirmed system email sender, if it can send now.

    Returns ``(connection, extension_key)``. Only the connection a platform
    administrator chose in Settings -> Email (or the one an upgraded install was
    pinned to once) is ever used; there is no fallback to another connection.
    """
    from core.application.extensions.system_email_sender import sender_status

    if bl is None:
        return None
    try:
        status = sender_status(bl)
    except Exception as exc:
        logger.debug("system email sender could not be read: %s", type(exc).__name__)
        return None
    if not status.available:
        return None
    extension_key = _text(
        status.extension.get("extension_key") or status.extension.get("extension_id")
    ) or _text(status.connection.get("extension_id"))
    return dict(status.connection), extension_key


def system_email_available(bl: Any = None, *, clock: Any = time.monotonic) -> bool:
    """Whether the platform can send email: a confirmed sender can send now.

    Asked on every app load (the sign-in page shows "Forgot password?" only
    when it is true), so the answer is kept for a short while.
    """
    from core.application.extensions.system_email_sender import cached_availability

    try:
        return cached_availability(bl if bl is not None else _platform_store(), clock=clock)
    except Exception as exc:
        logger.debug("system email availability check failed: %s", type(exc).__name__)
        return False


def module_system_email_available() -> bool:
    """Read confirmed sender availability without pinning a sender or contacting it."""
    from core.application.extensions.system_email_sender import sender_status

    try:
        return sender_status(_platform_store(), allow_upgrade_pin=False).available
    except Exception as exc:
        logger.debug("Module system email availability check failed: %s", type(exc).__name__)
        return False


def send_module_system_email(
    *,
    recipient: str,
    subject: str,
    message: str,
    admission_check: Callable[[], bool] | None = None,
    store_factory: Callable[[], Any] = _platform_store,
) -> dict[str, Any]:
    """Trusted control-role port for a plain-text notice through the confirmed sender."""
    from core.application.auth.email import normalize_email_address

    try:
        recipient = normalize_email_address(recipient)
    except ValueError:
        return {"ok": False, "reason": "invalid_recipient"}
    normalized_subject = " ".join(_text(subject).split())
    normalized_message = _text(message)
    if not normalized_subject or not normalized_message:
        return {"ok": False, "reason": "invalid_message"}
    try:
        return _send_message(
            "module_notice",
            recipient=recipient,
            subject=normalized_subject,
            message=normalized_message,
            store=store_factory(),
            module_admission=admission_check,
            recipient_sensitive=True,
        )
    except Exception as exc:
        logger.warning("Module system email failed: %s", type(exc).__name__)
        return {"ok": False, "reason": "send_failed"}


def _send(kind: str, *, recipient: str, locale: str, bl: Any = None, **values: Any) -> dict:
    normalized_recipient = _normalize_email(recipient)
    if not normalized_recipient:
        return {"ok": False, "reason": "invalid_recipient"}
    subject, message = render_system_email(kind, locale=locale, **values)
    return _send_message(
        kind,
        recipient=normalized_recipient,
        subject=subject,
        message=message,
        store=bl if bl is not None else _platform_store(),
    )


def _send_message(
    kind: str,
    *,
    recipient: str,
    subject: str,
    message: str,
    store: Any,
    module_admission: Callable[[], bool] | None = None,
    recipient_sensitive: bool = False,
) -> dict[str, Any]:
    from core.application.extensions import system_email_sender
    from core.application.notifications.delivery import (
        NotificationAuthorizationRequired,
        PreparedDeliveryTarget,
        build_notification_connection_target,
        deliver_direct_notification,
    )

    # One read of the setting and the connection; the send is built from it.
    try:
        status = (
            system_email_sender.sender_status(store, allow_upgrade_pin=False)
            if recipient_sensitive
            else system_email_sender.sender_status(store)
        )
    except Exception as exc:
        logger.warning("System email sender could not be read: %s", type(exc).__name__)
        return {"ok": False, "reason": "disabled_or_unconfigured"}
    if not status.available:
        return {"ok": False, "reason": "disabled_or_unconfigured"}
    extension_key = _text(
        status.extension.get("extension_key") or status.extension.get("extension_id")
    ) or _text(status.connection.get("extension_id"))
    try:
        runtime_connection, logged_connection = build_notification_connection_target(
            store, status.connection
        )
    except NotificationAuthorizationRequired:
        logger.warning("System email %s was not delivered: authorization_required", kind)
        return {"ok": False, "reason": "send_failed", "provider": extension_key}
    except Exception as exc:
        logger.warning("System email %s was not delivered: %s", kind, type(exc).__name__)
        return {"ok": False, "reason": "send_failed", "provider": extension_key}
    prepared = PreparedDeliveryTarget(
        extension=status.extension,
        extension_install_id=_text(status.connection.get("extension_install_id")),
        connection_id=_text(status.connection.get("connection_id")),
        runtime_connection=runtime_connection,
        logged_connection=logged_connection,
        capability=status.capability,
    )

    def check_admission() -> str:
        # Run the caller's check before the final sender read, preserving the
        # sender admission point even when the caller uses its own database.
        if module_admission is not None and module_admission() is not True:
            return "delivery_not_admitted"
        return system_email_sender.admission_check(store, status)

    result = deliver_direct_notification(
        store,
        connection=status.connection,
        extension_key=extension_key,
        event_type=f"system.{kind}",
        recipients=[recipient],
        subject=subject,
        message=message,
        prepared_target=prepared,
        admission_check=check_admission,
        payload_sensitive=True,
        **({"recipient_sensitive": True} if recipient_sensitive else {}),
    )
    if _text(result.get("status")) == "delivered":
        return {"ok": True, "reason": "sent", "provider": extension_key}
    from core.application.security.credential_redaction import redact_text

    error_text = _text(result.get("error_text"))
    reason = (
        error_text
        if error_text in {system_email_sender.SYSTEM_SENDER_CHANGED, "delivery_not_admitted"}
        else "send_failed"
    )
    logger.warning(
        "System email %s was not delivered through %s: %s",
        kind,
        extension_key,
        reason if recipient_sensitive else redact_text(error_text) or "delivery failed",
    )
    return {"ok": False, "reason": reason, "provider": extension_key}


def send_password_reset_email(
    *,
    recipient: str,
    reset_url: str,
    expires_in_minutes: int,
    username: str = "",
    locale: str = "",
    bl: Any = None,
) -> dict[str, Any]:
    return _send(
        "password_reset",
        recipient=recipient,
        locale=locale,
        bl=bl,
        username=username,
        reset_url=reset_url,
        expires_in_minutes=max(1, int(expires_in_minutes or 1)),
    )


def send_email_change_verification_email(
    *,
    recipient: str,
    new_email: str,
    verification_url: str,
    expires_in_minutes: int,
    display_name: str = "",
    locale: str = "",
    bl: Any = None,
) -> dict[str, Any]:
    """*recipient* is the new address the user wants to verify."""
    return _send(
        "email_change_verification",
        recipient=recipient,
        locale=locale,
        bl=bl,
        display_name=display_name,
        new_email=new_email,
        verification_url=verification_url,
        expires_in_minutes=max(1, int(expires_in_minutes or 1)),
    )


def send_signup_notification_email(
    *,
    recipient: str,
    display_name: str = "",
    locale: str = "",
    bl: Any = None,
) -> dict[str, Any]:
    """Welcome a newly created user. Skipped quietly when there is no email."""
    return _send(
        "signup_notification",
        recipient=recipient,
        locale=locale,
        bl=bl,
        display_name=display_name,
        email=_normalize_email(recipient),
    )


def send_account_invitation_email(
    *,
    recipient: str,
    inviter: str,
    company: str,
    role: str,
    invitation_url: str,
    expires_in_days: int,
    locale: str = "",
    bl: Any = None,
) -> dict[str, Any]:
    """Send an invitation to join ``company`` with its single-use link (ADR 0085)."""
    return _send(
        "account_invitation",
        recipient=recipient,
        locale=locale,
        bl=bl,
        inviter=inviter,
        company=company,
        role=role,
        invitation_url=invitation_url,
        expires_in_days=max(1, int(expires_in_days or 1)),
    )


def send_account_admin_setup_email(
    *,
    recipient: str,
    company: str,
    setup_url: str,
    expires_in_days: int,
    locale: str = "",
    bl: Any = None,
) -> dict[str, Any]:
    """Send a new company administrator their single-use password-setup link."""
    return _send(
        "account_admin_setup",
        recipient=recipient,
        locale=locale,
        bl=bl,
        company=company,
        setup_url=setup_url,
        expires_in_days=max(1, int(expires_in_days or 1)),
    )


def send_email_address_in_use_email(
    *,
    recipient: str,
    locale: str = "",
    bl: Any = None,
) -> dict[str, Any]:
    """Tell the owner of ``recipient`` that it was entered as another sign-in email.

    Sent instead of a verification link when the requested new address already
    belongs to someone, so the requester's answer is the same either way (ADR 0085).
    """
    return _send(
        "email_address_in_use",
        recipient=recipient,
        locale=locale,
        bl=bl,
        email=_normalize_email(recipient),
    )


def send_agent_connection_expiring_email(
    *,
    recipient: str,
    client: str,
    end_date: str,
    agents_url: str,
    oauth_app: bool,
    display_name: str = "",
    locale: str = "",
    bl: Any = None,
) -> dict[str, Any]:
    """Tell the owner that an AI agent connection stops working on ``end_date``.

    ``oauth_app`` is a cloud client connected through OAuth consent, renewed from the
    client itself; otherwise it is a personal agent token, renewed with Connect again.
    """
    return _send(
        "agent_app_connection_expiring" if oauth_app else "agent_connection_expiring",
        recipient=recipient,
        locale=locale,
        bl=bl,
        display_name=display_name,
        client=client,
        end_date=end_date,
        agents_url=agents_url,
    )


def send_extension_install_request_decided_email(
    *,
    recipient: str,
    approved: bool,
    extension: str,
    extension_url: str = "",
    reason: str = "",
    display_name: str = "",
    locale: str = "",
    bl: Any = None,
) -> dict[str, Any]:
    """Tell a company administrator that its extension install request was decided.

    ``approved`` names the extension that is now available, with a link to its page;
    otherwise the request was declined, with ``reason`` when one was given (ADR 0084).
    """
    if approved:
        kind = "extension_install_request_approved"
    elif _text(reason):
        kind = "extension_install_request_declined_with_reason"
    else:
        kind = "extension_install_request_declined"
    return _send(
        kind,
        recipient=recipient,
        locale=locale,
        bl=bl,
        display_name=display_name,
        extension=extension,
        extension_url=extension_url,
        reason=reason,
    )


def send_extension_install_requested_email(
    *,
    recipient: str,
    company: str,
    requester: str,
    extension: str,
    requests_url: str = "",
    note: str = "",
    display_name: str = "",
    locale: str = "",
    bl: Any = None,
) -> dict[str, Any]:
    """Tell a company's administrator that a person there asks for an extension (ADR 0084)."""
    kind = "extension_install_requested_with_note" if _text(note) else "extension_install_requested"
    return _send(
        kind,
        recipient=recipient,
        locale=locale,
        bl=bl,
        display_name=display_name,
        company=company,
        requester=requester,
        extension=extension,
        requests_url=requests_url,
        note=note,
    )


__all__ = [
    "find_email_connection",
    "render_system_email",
    "send_account_admin_setup_email",
    "send_account_invitation_email",
    "send_agent_connection_expiring_email",
    "send_email_address_in_use_email",
    "send_email_change_verification_email",
    "send_extension_install_request_decided_email",
    "send_extension_install_requested_email",
    "send_password_reset_email",
    "send_signup_notification_email",
    "system_email_available",
]
