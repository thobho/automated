"""Inquiry form, draft summary, sending and the two sent views (US-5.1, US-5.2). Views parse the
request, call `services`, render."""

from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.permissions import role_required
from apps.institutions import services as institution_services

from . import lifecycle, services
from .forms import DeclineForm, InquiryForm, MessageForm, OfferForm
from .models import InquiryStatus, RecipientStatus, Side


def _form(request, artists, action, offer=None):
    """The form for 1-3 resolved artists. An institution member gets a stored draft; if their
    e-mail is not confirmed yet they go to log in (which confirms it) with `next` pointing at
    that draft, so it opens in whichever browser they confirm in. An anonymous visitor gets
    their values kept in the session and goes to log in, with `next` pointing back here.
    `offer` preselects an offer on a fresh form; values kept in the session win over it."""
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
        if initial is None:
            initial = {}
            if member is not None:
                initial["place"] = services.default_place(member.institution)
            if offer is not None:
                initial["offer"] = offer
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
    """The form for one published artist (the profile page's buttons). `?oferta=<id>` (an offer
    card's link) preselects that offer when it is one of the artist's published offers."""
    artist = services.published_artist(slug)
    if artist is None:
        raise Http404
    offer = None
    if request.method != "POST":
        offer = services.preselected_offer(artist, request.GET.get("oferta"))
    return _form(request, [artist], reverse("inquiries:new", args=[slug]), offer)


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
    answers = services.answers_of(inquiry)
    return render(
        request,
        "inquiries/sent.html",
        {
            "inquiry": inquiry,
            "contacts": services.contacts_of(inquiry),
            "answers": answers,
            "offers": sorted(
                (r for r in answers if hasattr(r, "offer_answer")),
                key=lambda r: (r.offer_answer.price_pln, r.pk),
            ),
            "others": [r for r in answers if not hasattr(r, "offer_answer")],
            "decidable": inquiry.status != InquiryStatus.ACCEPTED,
            "performance_link": lifecycle.performance_due(request.user, inquiry.pk),
        },
    )


@never_cache
@role_required("institution")
@require_http_methods(["GET", "HEAD", "POST"])
def accept(request, inquiry_id, recipient_id):
    """GET: the confirmation step with the D20 note. POST: accept the offer (preliminary
    reservation). A refused decision (already accepted, expired, repeat) changes nothing and goes
    back to the inquiry page with a Polish message."""
    inquiry = services.sent_for(request.user, inquiry_id)
    if inquiry is None or not request.user.is_confirmed:
        raise Http404
    if request.method == "POST":
        try:
            done = services.accept_offer(request.user, inquiry_id, recipient_id)
        except services.DecisionRefused as refused:
            messages.error(request, refused.message)
            return redirect("inquiries:sent", inquiry_id=inquiry_id)
        if done is None:
            raise Http404
        messages.success(
            request, _("Oferta zaakceptowana jako wstępna rezerwacja. Wysłaliśmy e-maile.")
        )
        return redirect("inquiries:sent", inquiry_id=inquiry_id)
    row = next((r for r in services.offers_of(inquiry) if r.pk == recipient_id), None)
    if row is None:
        raise Http404
    if inquiry.status == InquiryStatus.ACCEPTED or row.status != RecipientStatus.OFFER_SENT:
        messages.error(request, _("Ta oferta nie czeka już na decyzję. Nic nie zmieniono."))
        return redirect("inquiries:sent", inquiry_id=inquiry_id)
    return render(
        request,
        "inquiries/accept.html",
        {"inquiry": inquiry, "row": row, "offer": row.offer_answer},
    )


@never_cache
@role_required("institution")
@require_POST
def reject(request, inquiry_id, recipient_id):
    """Reject one offer; nothing is e-mailed."""
    try:
        done = services.reject_offer(request.user, inquiry_id, recipient_id)
    except services.DecisionRefused as refused:
        messages.error(request, refused.message)
        return redirect("inquiries:sent", inquiry_id=inquiry_id)
    if done is None:
        raise Http404
    messages.success(request, _("Oferta została odrzucona."))
    return redirect("inquiries:sent", inquiry_id=inquiry_id)


@never_cache
@role_required("artist")
@require_GET
def received(request, inquiry_id):
    """Inbox detail: the inquiry as the recipient artist sees it, with their own status and the
    institution's verification. The first open sets `read_at`. Another artist gets 404."""
    row = services.open_received(request.user, inquiry_id)
    if row is None:
        raise Http404
    return _received_page(request, row)


def _received_page(request, row, *, offer_form=None, decline_form=None, status=200):
    """The inbox detail. A recipient still `new` gets the two answer forms (no JavaScript);
    an answered one shows its answer read-only."""
    inquiry = row.inquiry
    context = {
        "inquiry": inquiry,
        "artist": row.artist,
        "recipient": row,
        "institution": inquiry.institution,
        "artist_count": services.recipient_count(inquiry),
        "message_count": row.messages.count(),
        "can_answer": row.status == RecipientStatus.NEW,
        "offer_answer": getattr(row, "offer_answer", None),
        "decline_answer": getattr(row, "decline_answer", None),
        "contact": services.institution_contact(inquiry) if row.is_chosen else None,
        "performance_link": lifecycle.performance_due(request.user, inquiry.pk),
    }
    if context["can_answer"]:
        context["offer_form"] = offer_form or OfferForm(
            initial={
                "billing_form": services.default_billing_form(row.artist),
                "valid_until": services.default_valid_until(),
            }
        )
        context["decline_form"] = decline_form or DeclineForm()
    return render(request, "inquiries/received.html", context, status=status)


def _answer(request, inquiry_id, form_class, service, success):
    """Shared by the two answer POSTs. 404 for anyone but the recipient artist; an inquiry that is
    already answered (repeat, double click) changes nothing and says so."""
    row = services.open_received(request.user, inquiry_id)
    if row is None:
        raise Http404
    already = _("Na to zapytanie już odpowiedziałeś. Odpowiedzi nie można zmienić.")
    if row.status != RecipientStatus.NEW:
        messages.info(request, already)
        return redirect("inquiries:received", inquiry_id=inquiry_id)
    form = form_class(request.POST)
    invalid = {"offer_form": None, "decline_form": None}
    key = "offer_form" if form_class is OfferForm else "decline_form"
    if form.is_valid():
        try:
            answered = service(request.user, inquiry_id, form.cleaned_data)
        except services.AnswerRefused as refused:
            messages.info(request, refused.message)
            return redirect("inquiries:received", inquiry_id=inquiry_id)
        except services.AnswerInvalid as exc:
            for field, message in exc.errors.items():
                form.add_error(field if field in form.fields else None, message)
        else:
            if answered is None:
                raise Http404
            messages.success(request, success)
            return redirect("inquiries:received", inquiry_id=inquiry_id)
    invalid[key] = form
    return _received_page(request, row, status=400, **invalid)


@never_cache
@role_required("artist")
@require_POST
def offer(request, inquiry_id):
    """The artist sends an offer (US-5.4)."""
    return _answer(
        request, inquiry_id, OfferForm, services.send_offer, _("Oferta została wysłana placówce.")
    )


@never_cache
@role_required("artist")
@require_POST
def decline(request, inquiry_id):
    """The artist declines with a reason (US-5.4)."""
    return _answer(
        request, inquiry_id, DeclineForm, services.decline, _("Odmowa została wysłana placówce.")
    )


@never_cache
@role_required("artist", "institution")
@require_http_methods(["GET", "HEAD", "POST"])
def performance(request, inquiry_id):
    """ "Czy występ się odbył?" (US-5.7, D22): the artist and the institution of the accepted
    offer, once the performance date has passed. POST stores the viewer's answer; only the
    institution's answer sets the final status. Everyone else gets 404."""
    if request.method == "POST":
        answer = request.POST.get("answer")
        if answer not in ("yes", "no"):
            messages.error(request, _("Wybierz jedną z odpowiedzi."))
            return redirect("inquiries:performance", inquiry_id=inquiry_id)
        try:
            case = lifecycle.answer_performance(request.user, inquiry_id, answer == "yes")
        except lifecycle.PerformanceRefused as refused:
            messages.error(request, refused.message)
            return redirect("inquiries:performance", inquiry_id=inquiry_id)
        if case is None:
            raise Http404
        messages.success(request, _("Dziękujemy, odpowiedź została zapisana."))
        return redirect("inquiries:performance", inquiry_id=inquiry_id)
    case = lifecycle.performance_case(request.user, inquiry_id)
    if case is None:
        raise Http404
    return render(
        request,
        "inquiries/performance.html",
        {
            "case": case,
            "inquiry": case.recipient.inquiry,
            "date": services.performance_date(case.recipient),
            "back_url": reverse(
                "inquiries:received" if case.side == "artist" else "inquiries:sent",
                args=[inquiry_id],
            ),
        },
    )


@never_cache
@role_required("artist", "institution")
@require_http_methods(["GET", "HEAD", "POST"])
def thread(request, inquiry_id, recipient_id):
    """The message thread of one artist of an inquiry (US-5.6): the recipient artist and the
    members of the sending institution only; everyone else, other artists of the same inquiry
    and drafts get 404. POST adds a message (no JavaScript); an invalid text shows the form
    again."""
    form = MessageForm(request.POST or None)
    status = 200
    if request.method == "POST":
        try:
            posted = services.post_message(
                request.user, inquiry_id, recipient_id, request.POST.get("body", "")
            )
        except services.MessageInvalid as invalid:
            form.add_error("body", invalid.message)
            status = 400
        else:
            if posted is None:
                raise Http404
            return redirect("inquiries:thread", inquiry_id=inquiry_id, recipient_id=recipient_id)
    elif not form.is_bound:
        form = MessageForm()
    case = services.thread_for(request.user, inquiry_id, recipient_id)
    if case is None:
        raise Http404
    inquiry = case.recipient.inquiry
    is_artist = case.side == Side.ARTIST
    context = {
        "thread": case,
        "inquiry": inquiry,
        "form": form,
        "artist": case.recipient.artist,
        "institution": inquiry.institution,
        "is_artist": is_artist,
        "back_url": reverse(
            "inquiries:received" if is_artist else "inquiries:sent", args=[inquiry_id]
        ),
    }
    return render(request, "inquiries/thread.html", context, status=status)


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
