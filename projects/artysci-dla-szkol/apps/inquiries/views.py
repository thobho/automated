"""Inquiry form, draft summary, sending and the two sent views (US-5.1, US-5.2). Views parse the
request, call `services`, render."""

from urllib.parse import urlencode

from django.contrib.auth.views import redirect_to_login
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.permissions import role_required
from apps.institutions import services as institution_services

from . import services
from .forms import InquiryForm
from .models import RecipientStatus


def _form(request, artists, action):
    """The form for 1-3 resolved artists. An institution member gets a stored draft; if their
    e-mail is not confirmed yet they go to log in (which confirms it) with `next` pointing at
    that draft, so it opens in whichever browser they confirm in. An anonymous visitor gets
    their values kept in the session and goes to log in, with `next` pointing back here."""
    key = "+".join(a.slug for a in artists)
    member = institution_services.member_for(request.user)
    ready = member is not None and request.user.is_confirmed
    many = len(artists) > 1
    if request.method == "POST":
        form = InquiryForm(request.POST, artist=artists[0], multiple=many)
        if form.is_valid():
            if member is not None:
                inquiry = services.save_draft(member, artists, form.cleaned_data)
                services.drop_stash(request.session, key)
                if ready:
                    return redirect("inquiries:detail", inquiry_id=inquiry.pk)
                return redirect_to_login(reverse("inquiries:detail", args=[inquiry.pk]))
            services.stash(request.session, key, form.cleaned_data)
            return redirect_to_login(request.get_full_path())
        status = 400
    else:
        initial = services.stashed(request.session, key)
        if initial is None and member is not None:
            initial = {"place": services.default_place(member.institution)}
        form = InquiryForm(initial=initial or {}, artist=artists[0], multiple=many)
        status = 200
    context = {
        "form": form,
        "artists": artists,
        "names": ", ".join(a.name for a in artists),
        "many": many,
        "action": action,
        "anonymous": not request.user.is_authenticated,
        "unconfirmed": member is not None and not ready,
        "here": request.get_full_path(),
        "register_url": reverse("institutions:register"),
    }
    return render(request, "inquiries/form.html", context, status=status)


@never_cache
@role_required("anonymous", "institution")
@require_http_methods(["GET", "HEAD", "POST"])
def new(request, slug):
    """The form for one published artist (the profile page's button)."""
    artist = services.published_artist(slug)
    if artist is None:
        raise Http404
    return _form(request, [artist], reverse("inquiries:new", args=[slug]))


@never_cache
@role_required("anonymous", "institution")
@require_http_methods(["GET", "HEAD", "POST"])
def new_many(request):
    """The form for the artists ticked in the catalog (`?artysta=a&artysta=b`, at most 3).
    The server checks the choice again: the count, duplicates and publication."""
    slugs = request.GET.getlist("artysta")
    try:
        artists = services.resolve_artists(slugs)
    except services.SendRefused as refused:
        return render(request, "inquiries/refused.html", {"message": refused.message}, status=400)
    action = reverse("inquiries:new_many") + "?" + urlencode([("artysta", s) for s in slugs])
    return _form(request, artists, action)


@never_cache
@role_required("institution")
@require_GET
def detail(request, inquiry_id):
    """The summary of a draft, with the "Wyślij" button. Members of other institutions get 404; a
    member whose e-mail is not confirmed yet goes to log in first (the e-mailed link confirms it
    and comes back here). A sent inquiry goes to its confirmation page."""
    inquiry = services.draft_for(request.user, inquiry_id)
    if inquiry is None:
        raise Http404
    if not request.user.is_confirmed:
        return redirect_to_login(request.path)
    if inquiry.status != "draft":
        return redirect("inquiries:sent", inquiry_id=inquiry.pk)
    return _summary(request, inquiry)


def _summary(request, inquiry, error="", status=200):
    context = {"inquiry": inquiry, "artists": services.recipients_of(inquiry), "error": error}
    return render(request, "inquiries/detail.html", context, status=status)


@never_cache
@role_required("institution")
@require_POST
def send(request, inquiry_id):
    """Send the draft. A repeated POST (double click) sends nothing more and shows the same
    confirmation page."""
    inquiry = services.draft_for(request.user, inquiry_id)
    if inquiry is None:
        raise Http404
    if not request.user.is_confirmed:
        return redirect_to_login(reverse("inquiries:detail", args=[inquiry.pk]))
    try:
        sent = services.send(request.user, inquiry_id)
    except services.SendRefused as refused:
        return _summary(request, inquiry, error=refused.message, status=400)
    if sent is None:
        raise Http404
    return redirect("inquiries:sent", inquiry_id=sent.pk)


@never_cache
@role_required("institution")
@require_GET
def sent(request, inquiry_id):
    """Confirmation page: each artist's name, page and contact (D9). Only members of the sending
    institution see it; anyone else, and a draft, gets 404."""
    inquiry = services.sent_for(request.user, inquiry_id)
    if inquiry is None:
        raise Http404
    return render(
        request,
        "inquiries/sent.html",
        {"inquiry": inquiry, "contacts": services.contacts_of(inquiry)},
    )


@never_cache
@role_required("artist")
@require_GET
def received(request, inquiry_id):
    """Inbox detail: the inquiry as the recipient artist sees it, with their own status and the
    institution's verification. The first open sets `read_at`. Another artist gets 404."""
    row = services.open_received(request.user, inquiry_id)
    if row is None:
        raise Http404
    inquiry = row.inquiry
    context = {
        "inquiry": inquiry,
        "artist": row.artist,
        "recipient": row,
        "institution": inquiry.institution,
        "artist_count": services.recipient_count(inquiry),
    }
    return render(request, "inquiries/received.html", context)


@never_cache
@role_required("artist")
@require_GET
def inbox(request):
    """The artist's inbox (US-5.3): sent inquiries, newest first, 20 per page, optional
    `?status=` filter that works without JavaScript."""
    status = request.GET.get("status", "")
    page = services.inbox_for(request.user, status=status, page=request.GET.get("page"))
    context = {
        "page": page,
        "status": status if status in RecipientStatus.values else "",
        "statuses": RecipientStatus.choices,
    }
    return render(request, "inquiries/inbox.html", context)
