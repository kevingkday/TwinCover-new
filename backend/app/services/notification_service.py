"""
Outbound Broker Notification Service (`notification_service.py`).

Sends automatic email alerts to the broker when a client signs a Renewal Application
or Statement of Values (SOV) PDF, attaching the sealed PDF + E&O Audit Certificate.

Supports four zero-bloat transports (checked in order):
  1. SendGrid HTTP API (`SENDGRID_API_KEY`)
  2. Resend HTTP API (`RESEND_API_KEY`)
  3. Standard SMTP / Gmail App Password (`SMTP_HOST`, `SMTP_USERNAME`, `SMTP_PASSWORD`)
  4. Cloudflare Worker SendGrid Relay (`EDGE_INTAKE_QUEUE_URL` + `INTAKE_WEBHOOK_SECRET`,
     where `SENDGRID_API_KEY` is stored as a Cloudflare Worker secret)

If neither transport is configured, logs an informational note and exits gracefully
without affecting client signing.
"""

import base64
import html
import logging
import os
import smtplib
from email.message import EmailMessage
from typing import Any, Dict, Optional

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024  # 10 MB


class NotificationService:
    """Delivers transactional broker alerts via Resend API or SMTP."""

    def get_transport_status(self) -> Dict[str, Any]:
        sendgrid_ready = bool((settings.SENDGRID_API_KEY or "").strip())
        resend_ready = bool((settings.RESEND_API_KEY or "").strip())
        smtp_ready = bool(
            (settings.SMTP_HOST or "").strip()
            and (settings.SMTP_USERNAME or "").strip()
            and (settings.SMTP_PASSWORD or "").strip()
        )
        edge_relay_ready = bool(
            (settings.EDGE_INTAKE_QUEUE_URL or "").strip()
            and (settings.INTAKE_WEBHOOK_SECRET or "").strip()
        )
        if sendgrid_ready:
            transport = "sendgrid"
        elif resend_ready:
            transport = "resend"
        elif smtp_ready:
            transport = "smtp"
        elif edge_relay_ready:
            transport = "cloudflare_sendgrid"
        else:
            transport = "unconfigured"
        from_email = (
            (settings.NOTIFICATION_FROM_EMAIL or "").strip()
            or (settings.SMTP_USERNAME or "").strip()
            or f"TwinCover Notifications <notifications@{settings.INTAKE_EMAIL_DOMAIN}>"
        )
        return {
            "enabled": bool(settings.NOTIFY_BROKER_ON_SIGN),
            "configured": sendgrid_ready or resend_ready or smtp_ready or edge_relay_ready,
            "transport": transport,
            "from_email": from_email,
        }

    def send_email(
        self,
        to_email: str,
        subject: str,
        text_body: str,
        html_body: Optional[str] = None,
        attachment_path: Optional[str] = None,
        attachment_filename: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Send an email using Resend API or SMTP. Never raises on unconfigured state."""
        status_info = self.get_transport_status()
        if not status_info["configured"]:
            logger.info(
                f"Broker email notification skipped (no RESEND_API_KEY or SMTP_* configured). "
                f"Intended recipient={to_email}, subject={subject!r}"
            )
            return {"sent": False, "transport": "unconfigured", "reason": "No email transport configured."}

        from_email = status_info["from_email"]
        pdf_bytes: Optional[bytes] = None
        pdf_name: Optional[str] = None

        if attachment_path and os.path.exists(attachment_path):
            try:
                size = os.path.getsize(attachment_path)
                if size <= MAX_ATTACHMENT_BYTES:
                    with open(attachment_path, "rb") as f:
                        pdf_bytes = f.read()
                    pdf_name = attachment_filename or os.path.basename(attachment_path)
                else:
                    logger.warning(f"Skipping PDF attachment ({size} bytes > 10 MB limit): {attachment_path}")
            except Exception as exc:
                logger.warning(f"Could not read attachment {attachment_path}: {exc}")

        if status_info["transport"] == "sendgrid":
            return self._send_via_sendgrid(
                from_email=from_email,
                to_email=to_email,
                subject=subject,
                text_body=text_body,
                html_body=html_body,
                pdf_bytes=pdf_bytes,
                pdf_name=pdf_name,
            )

        if status_info["transport"] == "resend":
            return self._send_via_resend(
                from_email=from_email,
                to_email=to_email,
                subject=subject,
                text_body=text_body,
                html_body=html_body,
                pdf_bytes=pdf_bytes,
                pdf_name=pdf_name,
            )

        if status_info["transport"] == "cloudflare_sendgrid":
            return self._send_via_cloudflare_relay(
                from_email=from_email,
                to_email=to_email,
                subject=subject,
                text_body=text_body,
                html_body=html_body,
                pdf_bytes=pdf_bytes,
                pdf_name=pdf_name,
            )

        return self._send_via_smtp(
            from_email=from_email,
            to_email=to_email,
            subject=subject,
            text_body=text_body,
            html_body=html_body,
            pdf_bytes=pdf_bytes,
            pdf_name=pdf_name,
        )

    def _send_via_cloudflare_relay(
        self,
        from_email: str,
        to_email: str,
        subject: str,
        text_body: str,
        html_body: Optional[str],
        pdf_bytes: Optional[bytes],
        pdf_name: Optional[str],
    ) -> Dict[str, Any]:
        base_url = (settings.EDGE_INTAKE_QUEUE_URL or "").strip().rstrip("/")
        payload: Dict[str, Any] = {
            "from": from_email,
            "to": to_email,
            "subject": subject,
            "text": text_body,
        }
        if html_body:
            payload["html"] = html_body
        if pdf_bytes and pdf_name:
            payload["attachments"] = [
                {
                    "filename": pdf_name,
                    "content_type": "application/pdf",
                    "content_base64": base64.b64encode(pdf_bytes).decode("ascii"),
                }
            ]

        try:
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(
                    f"{base_url}/notify/email",
                    headers={
                        "X-TwinCover-Intake-Secret": settings.INTAKE_WEBHOOK_SECRET,
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
            if 200 <= resp.status_code < 300:
                logger.info(f"Sent broker notification via Cloudflare SendGrid relay to {to_email}: {subject}")
                return {"sent": True, "transport": "cloudflare_sendgrid", "status_code": resp.status_code}
            logger.error(f"Cloudflare SendGrid relay error ({resp.status_code}): {resp.text[:300]}")
            return {
                "sent": False,
                "transport": "cloudflare_sendgrid",
                "reason": f"HTTP {resp.status_code}: {resp.text[:200]}",
            }
        except Exception as exc:
            logger.error(f"Cloudflare SendGrid relay request failed: {exc}")
            return {"sent": False, "transport": "cloudflare_sendgrid", "reason": str(exc)}

    def _send_via_sendgrid(
        self,
        from_email: str,
        to_email: str,
        subject: str,
        text_body: str,
        html_body: Optional[str],
        pdf_bytes: Optional[bytes],
        pdf_name: Optional[str],
    ) -> Dict[str, Any]:
        from email.utils import parseaddr

        from_name, from_addr = parseaddr(from_email)
        from_obj: Dict[str, str] = {"email": from_addr or from_email}
        if from_name:
            from_obj["name"] = from_name

        content = [{"type": "text/plain", "value": text_body}]
        if html_body:
            content.append({"type": "text/html", "value": html_body})

        payload: Dict[str, Any] = {
            "personalizations": [{"to": [{"email": to_email}]}],
            "from": from_obj,
            "subject": subject,
            "content": content,
        }
        if pdf_bytes and pdf_name:
            payload["attachments"] = [
                {
                    "content": base64.b64encode(pdf_bytes).decode("ascii"),
                    "type": "application/pdf",
                    "filename": pdf_name,
                    "disposition": "attachment",
                }
            ]

        try:
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(
                    "https://api.sendgrid.com/v3/mail/send",
                    headers={
                        "Authorization": f"Bearer {(settings.SENDGRID_API_KEY or '').strip()}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
            if 200 <= resp.status_code < 300:
                logger.info(f"Sent broker notification via SendGrid to {to_email}: {subject}")
                return {"sent": True, "transport": "sendgrid", "status_code": resp.status_code}
            logger.error(f"SendGrid API error ({resp.status_code}): {resp.text[:300]}")
            return {"sent": False, "transport": "sendgrid", "reason": f"HTTP {resp.status_code}: {resp.text[:200]}"}
        except Exception as exc:
            logger.error(f"SendGrid API request failed: {exc}")
            return {"sent": False, "transport": "sendgrid", "reason": str(exc)}

    def _send_via_resend(
        self,
        from_email: str,
        to_email: str,
        subject: str,
        text_body: str,
        html_body: Optional[str],
        pdf_bytes: Optional[bytes],
        pdf_name: Optional[str],
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "from": from_email,
            "to": [to_email],
            "subject": subject,
            "text": text_body,
        }
        if html_body:
            payload["html"] = html_body
        if pdf_bytes and pdf_name:
            payload["attachments"] = [
                {
                    "filename": pdf_name,
                    "content": base64.b64encode(pdf_bytes).decode("ascii"),
                }
            ]

        try:
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(
                    "https://api.resend.com/emails",
                    headers={
                        "Authorization": f"Bearer {settings.RESEND_API_KEY}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
            if 200 <= resp.status_code < 300:
                logger.info(f"Sent broker notification via Resend to {to_email}: {subject}")
                return {"sent": True, "transport": "resend", "status_code": resp.status_code}
            logger.error(f"Resend API error ({resp.status_code}): {resp.text[:300]}")
            return {"sent": False, "transport": "resend", "reason": f"HTTP {resp.status_code}: {resp.text[:200]}"}
        except Exception as exc:
            logger.error(f"Resend API request failed: {exc}")
            return {"sent": False, "transport": "resend", "reason": str(exc)}

    def _send_via_smtp(
        self,
        from_email: str,
        to_email: str,
        subject: str,
        text_body: str,
        html_body: Optional[str],
        pdf_bytes: Optional[bytes],
        pdf_name: Optional[str],
    ) -> Dict[str, Any]:
        msg = EmailMessage()
        msg["From"] = from_email
        msg["To"] = to_email
        msg["Subject"] = subject
        msg.set_content(text_body)
        if html_body:
            msg.add_alternative(html_body, subtype="html")
        if pdf_bytes and pdf_name:
            msg.add_attachment(
                pdf_bytes,
                maintype="application",
                subtype="pdf",
                filename=pdf_name,
            )

        host = (settings.SMTP_HOST or "").strip()
        port = int(settings.SMTP_PORT or 587)
        username = (settings.SMTP_USERNAME or "").strip()
        password = (settings.SMTP_PASSWORD or "").strip()

        try:
            if port == 465:
                with smtplib.SMTP_SSL(host, port, timeout=20) as server:
                    server.login(username, password)
                    server.send_message(msg)
            else:
                with smtplib.SMTP(host, port, timeout=20) as server:
                    server.ehlo()
                    if settings.SMTP_USE_TLS:
                        server.starttls()
                        server.ehlo()
                    server.login(username, password)
                    server.send_message(msg)
            logger.info(f"Sent broker notification via SMTP ({host}) to {to_email}: {subject}")
            return {"sent": True, "transport": "smtp"}
        except Exception as exc:
            logger.error(f"SMTP send failed ({host}:{port}): {exc}")
            return {"sent": False, "transport": "smtp", "reason": str(exc)}

    def notify_broker_document_signed(
        self,
        broker_email: str,
        broker_name: str,
        document_title: str,
        client_name: str,
        signer_name: str,
        signer_position: Optional[str],
        signer_email: Optional[str],
        signed_at_iso: str,
        signed_sha256: str,
        signed_pdf_path: Optional[str] = None,
        signed_pdf_filename: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Notify the broker immediately when a client electronically signs a form."""
        if not settings.NOTIFY_BROKER_ON_SIGN or not broker_email:
            return {"sent": False, "transport": "disabled", "reason": "Notifications disabled or missing broker email."}

        app_url = (settings.PUBLIC_APP_URL or "https://twincover.com").rstrip("/")
        subject = f"Signed: {document_title} — {signer_name}"

        signer_line = signer_name
        if signer_position:
            signer_line += f" ({signer_position})"
        if signer_email:
            signer_line += f" <{signer_email}>"

        text_body = (
            f"Hi {broker_name or 'there'},\n\n"
            f"Your client has electronically signed a document in TwinCover:\n\n"
            f"  Document:   {document_title}\n"
            f"  Account:    {client_name}\n"
            f"  Signed By:  {signer_line}\n"
            f"  Signed UTC: {signed_at_iso}\n"
            f"  SHA-256:    {signed_sha256}\n\n"
            f"The sealed PDF (including the E&O Audit Certificate) is attached to this email "
            f"and has been archived automatically in the deal's Immutable Evidence Vault.\n\n"
            f"Open TwinCover: {app_url}\n"
        )

        html_body = f"""
        <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; max-width: 600px; color: #0F172A;">
          <div style="background: #0F172A; color: #FFFFFF; padding: 16px 20px; border-radius: 10px 10px 0 0;">
            <strong style="font-size: 16px;">TwinCover — Document Signed</strong>
          </div>
          <div style="border: 1px solid #E2E8F0; border-top: none; padding: 20px; border-radius: 0 0 10px 10px; background: #FFFFFF;">
            <p style="margin-top: 0;">Hi {html.escape(broker_name or 'there')},</p>
            <p>Your client has electronically signed and sealed the following form:</p>
            <table style="width: 100%; border-collapse: collapse; font-size: 13.5px; margin: 14px 0;">
              <tr><td style="padding: 6px 0; color: #64748B; width: 120px;"><strong>Document</strong></td><td style="padding: 6px 0;"><strong>{html.escape(document_title)}</strong></td></tr>
              <tr><td style="padding: 6px 0; color: #64748B;"><strong>Account</strong></td><td style="padding: 6px 0;">{html.escape(client_name)}</td></tr>
              <tr><td style="padding: 6px 0; color: #64748B;"><strong>Signed By</strong></td><td style="padding: 6px 0;">{html.escape(signer_line)}</td></tr>
              <tr><td style="padding: 6px 0; color: #64748B;"><strong>Signed (UTC)</strong></td><td style="padding: 6px 0;">{html.escape(signed_at_iso)}</td></tr>
              <tr><td style="padding: 6px 0; color: #64748B;"><strong>SHA-256</strong></td><td style="padding: 6px 0; font-family: monospace; font-size: 11.5px;">{html.escape(signed_sha256)}</td></tr>
            </table>
            <p style="font-size: 13px; color: #475569;">
              The sealed PDF (with appended E&amp;O Audit Certificate) is attached and archived in the deal&apos;s Immutable Evidence Vault.
            </p>
            <p style="margin: 18px 0 6px;">
              <a href="{html.escape(app_url)}" style="display: inline-block; background: #2563EB; color: #FFFFFF; text-decoration: none; padding: 10px 16px; border-radius: 8px; font-weight: 600; font-size: 13px;">
                Open TwinCover
              </a>
            </p>
          </div>
        </div>
        """

        return self.send_email(
            to_email=broker_email,
            subject=subject,
            text_body=text_body,
            html_body=html_body,
            attachment_path=signed_pdf_path,
            attachment_filename=signed_pdf_filename,
        )


notification_service = NotificationService()
