# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mail adapter (studio.mail) and the mail.send job."""
import socketserver
import threading
import uuid

import pytest

from jobhelpers import claim_until, clear_queue, enqueue, job_row
from studio.config import Settings
from studio.jobs.worker import Worker
from studio.mail import FAKE_OUTBOX, ConsoleMailer, FakeMailer, MailError, Message, SMTPMailer, get_mailer, queue_mail
from studio.mail import jobs as mail_jobs


@pytest.fixture(autouse=True)
def _outbox():
    FAKE_OUTBOX.reset()
    yield
    FAKE_OUTBOX.reset()


class _SMTPStub(socketserver.StreamRequestHandler):
    """Just enough SMTP: greets, accepts EHLO, then either accepts the message or refuses MAIL."""

    def handle(self):
        srv = self.server
        self.wfile.write(b"220 stub ESMTP\r\n")
        data_mode, lines = False, []
        for raw in self.rfile:
            line = raw.decode().rstrip("\r\n")
            if data_mode:
                if line == ".":
                    srv.received.append("\n".join(lines))
                    data_mode = False
                    self.wfile.write(b"250 queued\r\n")
                else:
                    lines.append(line)
                continue
            cmd = line.split(" ")[0].upper()
            if cmd in ("EHLO", "HELO"):
                self.wfile.write(b"250 stub\r\n")
            elif cmd == "MAIL":
                self.wfile.write(b"554 no thanks\r\n" if srv.refuse else b"250 ok\r\n")
            elif cmd == "RCPT":
                self.wfile.write(b"250 ok\r\n")
            elif cmd == "DATA":
                data_mode = True
                self.wfile.write(b"354 go\r\n")
            elif cmd == "QUIT":
                self.wfile.write(b"221 bye\r\n")
                return
            else:
                self.wfile.write(b"250 ok\r\n")


@pytest.fixture
def smtp_stub():
    servers = []

    def start(refuse: bool):
        srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _SMTPStub)
        srv.daemon_threads = True
        srv.refuse, srv.received = refuse, []
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return srv

    yield start
    for s in servers:
        s.shutdown()
        s.server_close()


MSG = Message("ana@example.com", "You're invited", "Open https://studio.test/invite/abc")


def test_fake_mailer_collects_and_can_fail():
    m = FakeMailer()
    m.send(MSG)
    assert m.outbox == [MSG]
    m.fail_with = "boom"
    with pytest.raises(MailError, match="boom"):
        m.send(MSG)


def test_test_env_always_uses_fake_mailer():
    assert get_mailer() is FAKE_OUTBOX


def test_console_mailer_logs(caplog):
    ConsoleMailer().send(MSG)
    assert "ana@example.com" in caplog.text and "invite/abc" in caplog.text


def test_settings_select_backend(monkeypatch):
    s = Settings(env="dev", mail_backend="smtp", smtp_url=None)
    monkeypatch.setattr("studio.mail.get_settings", lambda: s)
    with pytest.raises(MailError, match="STUDIO_SMTP_URL"):
        get_mailer()
    s.smtp_url = "smtp://u:p%40ss@mail.example.com:2525?starttls=1"
    m = get_mailer()
    assert isinstance(m, SMTPMailer)
    assert (m.host, m.port, m.user, m.password, m.starttls) == ("mail.example.com", 2525, "u", "p@ss", True)
    s.mail_backend = "console"
    assert isinstance(get_mailer(), ConsoleMailer)


def test_smtp_mailer_sends_to_server(smtp_stub):
    srv = smtp_stub(refuse=False)
    SMTPMailer(f"smtp://127.0.0.1:{srv.server_address[1]}", "Studio <s@studio.test>").send(MSG)
    [body] = srv.received
    assert "Subject: You're invited" in body and "invite/abc" in body


# --- the mail.send job -----------------------------------------------------------------------

@pytest.fixture
def queue_clean(database):
    clear_queue()
    yield
    clear_queue()


def run_one(job_id):
    Worker(["llm"]).run(claim_until("llm", job_id))


def test_mail_job_sends_with_fake_mailer(person, queue_clean):
    from studio.db import tenant_session
    with tenant_session(person.company_id) as db:
        job_id = queue_mail(db, uuid.UUID(person.company_id), MSG).id
    run_one(job_id)
    job = job_row(person, job_id)
    assert job.state == "succeeded" and job.result["backend"] == "fake"
    assert FAKE_OUTBOX.outbox == [MSG]


def test_failing_smtp_marks_job_failed(person, queue_clean, smtp_stub, monkeypatch):
    srv = smtp_stub(refuse=True)
    monkeypatch.setattr(mail_jobs, "get_mailer",
                        lambda: SMTPMailer(f"smtp://127.0.0.1:{srv.server_address[1]}", "s@studio.test"))
    job_id = enqueue(person, "mail.send", MSG.as_dict(), max_attempts=1)
    run_one(job_id)
    job = job_row(person, job_id)
    assert job.state == "failed"
    assert "MailError" in job.error and "554" in job.error
    assert srv.received == []
