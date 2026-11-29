"""Shared e-mail rendering (US-7.2, D133).

Every e-mail is rendered from `notifications/email/base.{html,txt}` through `render_email`: a
Polish greeting, a body, exactly one main button (`cta_url` + `cta_label`) and a short footer
saying why the person gets the message. No images, web fonts or tracking pixels; the link goes
straight to the service (D11, D29).

Rules for every e-mail template:
- No data about children (names, lists, notes).
- Inquiry and notice e-mails link to the service instead of quoting free text, except the thread
  preview of at most 200 characters (`preview`).

To add an e-mail: create `<prefix>.html` and `<prefix>.txt` extending the two base templates and
filling the `body` and `reason` blocks; call `render_email("<prefix>", context)` with `subject`,
`cta_url` and `cta_label` in the context.
"""

from urllib.parse import urlsplit

from django.template.loader import render_to_string

REQUIRED = ("subject", "cta_url", "cta_label")


class EmailRenderError(ValueError):
    """The e-mail cannot be rendered (missing subject, button label or a bad button link)."""


def render_email(template_prefix: str, context: dict) -> tuple[str, str, str]:
    """Return (subject, text_body, html_body) for `<prefix>.txt` and `<prefix>.html`.

    `context` must hold `subject`, `cta_label` and `cta_url`, an absolute http(s) link to the
    service. Anything missing raises `EmailRenderError`: nothing is rendered or queued.
    """
    for name in REQUIRED:
        if not str(context.get(name) or "").strip():
            raise EmailRenderError(f"e-mail context needs {name}")
    parts = urlsplit(str(context["cta_url"]))
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise EmailRenderError("cta_url must be an absolute http(s) link to the service")
    subject = " ".join(str(context["subject"]).split())  # a subject is one line
    context = {**context, "subject": subject}
    text = render_to_string(f"{template_prefix}.txt", context)
    html = render_to_string(f"{template_prefix}.html", context)
    return subject, text, html


def preview(text: str, limit: int = 200) -> str:
    """At most `limit` characters, cut on a word boundary with an ellipsis (thread e-mails)."""
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    if text[limit - 1] != " " and " " in cut:  # the cut falls inside a word: drop it
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,.;:-") + "…"
