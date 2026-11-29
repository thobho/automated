"""Inquiry form and draft summary (US-5.1). Views parse the request, call `services`, render."""

from django.contrib.auth.views import redirect_to_login
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.permissions import role_required
from apps.institutions import services as institution_services

from . import services
from .forms import InquiryForm


@never_cache
@role_required("anonymous", "institution")
@require_http_methods(["GET", "HEAD", "POST"])
def new(request, slug):
    """The form for a published artist. An institution member gets a stored draft; if their
    e-mail is not confirmed yet they go to log in (which confirms it) with `next` pointing at
    that draft, so it opens in whichever browser they confirm in. An anonymous visitor gets
    their values kept in the session and goes to log in, with `next` pointing back here."""
    artist = services.published_artist(slug)
    if artist is None:
        raise Http404
    member = institution_services.member_for(request.user)
    ready = member is not None and request.user.is_confirmed
    if request.method == "POST":
        form = InquiryForm(request.POST, artist=artist)
        if form.is_valid():
            if member is not None:
                inquiry = services.save_draft(member, artist, form.cleaned_data)
                services.drop_stash(request.session, slug)
                if ready:
                    return redirect("inquiries:detail", inquiry_id=inquiry.pk)
                return redirect_to_login(reverse("inquiries:detail", args=[inquiry.pk]))
            services.stash(request.session, slug, form.cleaned_data)
            return redirect_to_login(request.path)
        status = 400
    else:
        initial = services.stashed(request.session, slug)
        if initial is None and member is not None:
            initial = {"place": services.default_place(member.institution)}
        form = InquiryForm(initial=initial or {}, artist=artist)
        status = 200
    context = {
        "form": form,
        "artist": artist,
        "anonymous": not request.user.is_authenticated,
        "unconfirmed": member is not None and not ready,
        "here": request.path,
        "register_url": reverse("institutions:register"),
    }
    return render(request, "inquiries/form.html", context, status=status)


@never_cache
@role_required("institution")
@require_GET
def detail(request, inquiry_id):
    """The summary of a draft. Members of other institutions get 404; a member whose e-mail is
    not confirmed yet goes to log in first (the e-mailed link confirms it and comes back here)."""
    inquiry = services.draft_for(request.user, inquiry_id)
    if inquiry is None:
        raise Http404
    if not request.user.is_confirmed:
        return redirect_to_login(request.path)
    context = {"inquiry": inquiry, "artists": services.recipients_of(inquiry)}
    return render(request, "inquiries/detail.html", context)
