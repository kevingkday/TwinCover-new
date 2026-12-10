import os
import tempfile
from unittest.mock import MagicMock, patch

from app.core.config import settings
from app.services.notification_service import NotificationService


def test_unconfigured_notification_skips_gracefully():
    svc = NotificationService()
    with patch.object(settings, "SENDGRID_API_KEY", None), \
         patch.object(settings, "RESEND_API_KEY", None), \
         patch.object(settings, "SMTP_HOST", None), \
         patch.object(settings, "SMTP_USERNAME", None), \
         patch.object(settings, "SMTP_PASSWORD", None), \
         patch.object(settings, "EDGE_INTAKE_QUEUE_URL", None):
        status = svc.get_transport_status()
        assert status["configured"] is False
        assert status["transport"] == "unconfigured"

        res = svc.notify_broker_document_signed(
            broker_email="kevin@oceanfallsinsurance.com",
            broker_name="Kevin",
            document_title="Statement of Values (SOV)",
            client_name="MarjanDavinci Laser & Cosmetics",
            signer_name="Dr. Vahid",
            signer_position="Owner",
            signer_email="vahid@example.com",
            signed_at_iso="2026-12-09T20:40:06+00:00",
            signed_sha256="abc123",
        )
        assert res["sent"] is False
        assert res["transport"] == "unconfigured"


def test_smtp_notification_attaches_signed_pdf():
    svc = NotificationService()
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
        tf.write(b"%PDF-1.4\n%test signed pdf\n")
        pdf_path = tf.name

    try:
        fake_server = MagicMock()
        fake_smtp_cm = MagicMock()
        fake_smtp_cm.__enter__.return_value = fake_server

        with patch.object(settings, "SENDGRID_API_KEY", None), \
             patch.object(settings, "RESEND_API_KEY", None), \
             patch.object(settings, "SMTP_HOST", "smtp.gmail.com"), \
             patch.object(settings, "SMTP_PORT", 587), \
             patch.object(settings, "SMTP_USERNAME", "kevin@oceanfallsinsurance.com"), \
             patch.object(settings, "SMTP_PASSWORD", "app-pass-16chars"), \
             patch.object(settings, "SMTP_USE_TLS", True), \
             patch("smtplib.SMTP", return_value=fake_smtp_cm):
            res = svc.notify_broker_document_signed(
                broker_email="kevin@oceanfallsinsurance.com",
                broker_name="Kevin",
                document_title="Statement of Values (SOV)",
                client_name="MarjanDavinci Laser & Cosmetics",
                signer_name="Dr. Vahid",
                signer_position="Owner",
                signer_email="vahid@example.com",
                signed_at_iso="2026-12-09T20:40:06+00:00",
                signed_sha256="deadbeef1234",
                signed_pdf_path=pdf_path,
                signed_pdf_filename="SOV_SIGNED.pdf",
            )
            assert res["sent"] is True
            assert res["transport"] == "smtp"
            fake_server.starttls.assert_called_once()
            fake_server.login.assert_called_once_with("kevin@oceanfallsinsurance.com", "app-pass-16chars")
            fake_server.send_message.assert_called_once()
            sent_msg = fake_server.send_message.call_args[0][0]
            assert "Statement of Values (SOV)" in sent_msg["Subject"]
            assert sent_msg["To"] == "kevin@oceanfallsinsurance.com"
            attachments = list(sent_msg.iter_attachments())
            assert len(attachments) == 1
            assert attachments[0].get_filename() == "SOV_SIGNED.pdf"
    finally:
        if os.path.exists(pdf_path):
            os.remove(pdf_path)


def test_sendgrid_notification_attaches_signed_pdf():
    svc = NotificationService()
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
        tf.write(b"%PDF-1.4\n%test sendgrid signed pdf\n")
        pdf_path = tf.name

    try:
        fake_resp = MagicMock()
        fake_resp.status_code = 202
        fake_resp.text = ""
        fake_client = MagicMock()
        fake_client.post.return_value = fake_resp
        fake_cm = MagicMock()
        fake_cm.__enter__.return_value = fake_client

        with patch.object(settings, "SENDGRID_API_KEY", "SG.fake-key"), \
             patch.object(settings, "NOTIFICATION_FROM_EMAIL", "TwinCover <notifications@twincover.com>"), \
             patch("httpx.Client", return_value=fake_cm):
            res = svc.notify_broker_document_signed(
                broker_email="kevin@oceanfallsinsurance.com",
                broker_name="Kevin",
                document_title="Statement of Values (SOV)",
                client_name="MarjanDavinci Laser & Cosmetics",
                signer_name="Dr. Vahid",
                signer_position="Owner",
                signer_email="vahid@example.com",
                signed_at_iso="2026-12-09T20:40:06+00:00",
                signed_sha256="deadbeef1234",
                signed_pdf_path=pdf_path,
                signed_pdf_filename="SOV_SIGNED.pdf",
            )
            assert res["sent"] is True
            assert res["transport"] == "sendgrid"
            assert res["status_code"] == 202
            fake_client.post.assert_called_once()
            call_kwargs = fake_client.post.call_args.kwargs
            assert call_kwargs["headers"]["Authorization"] == "Bearer SG.fake-key"
            body = call_kwargs["json"]
            assert body["from"] == {"email": "notifications@twincover.com", "name": "TwinCover"}
            assert body["personalizations"][0]["to"][0]["email"] == "kevin@oceanfallsinsurance.com"
            assert len(body["attachments"]) == 1
            assert body["attachments"][0]["filename"] == "SOV_SIGNED.pdf"
    finally:
        if os.path.exists(pdf_path):
            os.remove(pdf_path)


def test_cloudflare_sendgrid_relay_attaches_signed_pdf():
    svc = NotificationService()
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.text = '{"sent": true}'
    fake_client = MagicMock()
    fake_client.post.return_value = fake_resp
    fake_cm = MagicMock()
    fake_cm.__enter__.return_value = fake_client

    with patch.object(settings, "SENDGRID_API_KEY", None), \
         patch.object(settings, "RESEND_API_KEY", None), \
         patch.object(settings, "SMTP_HOST", None), \
         patch.object(settings, "EDGE_INTAKE_QUEUE_URL", "https://twincover-email-intake.example.workers.dev"), \
         patch.object(settings, "INTAKE_WEBHOOK_SECRET", "secret-xyz"), \
         patch("httpx.Client", return_value=fake_cm):
        status = svc.get_transport_status()
        assert status["configured"] is True
        assert status["transport"] == "cloudflare_sendgrid"

        res = svc.notify_broker_document_signed(
            broker_email="kevin@oceanfallsinsurance.com",
            broker_name="Kevin",
            document_title="Statement of Values (SOV)",
            client_name="MarjanDavinci Laser & Cosmetics",
            signer_name="Dr. Vahid",
            signer_position="Owner",
            signer_email="vahid@example.com",
            signed_at_iso="2026-12-09T20:40:06+00:00",
            signed_sha256="deadbeef1234",
        )
        assert res["sent"] is True
        assert res["transport"] == "cloudflare_sendgrid"
        call_args = fake_client.post.call_args
        assert call_args.args[0] == "https://twincover-email-intake.example.workers.dev/notify/email"
        assert call_args.kwargs["headers"]["X-TwinCover-Intake-Secret"] == "secret-xyz"
