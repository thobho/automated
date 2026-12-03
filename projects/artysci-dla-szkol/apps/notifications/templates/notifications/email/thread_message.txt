{% extends "notifications/email/base.txt" %}{% load i18n %}{% block body %}{% if sender_name %}{% blocktranslate with name=sender_name %}Nowa wiadomość w wątku zapytania od: {{ name }}.{% endblocktranslate %}{% else %}{% translate "W wątku zapytania jest nowa wiadomość od drugiej strony." %}{% endif %}{% if count and count > 1 %}
{% translate "Liczba nowych wiadomości" %}: {{ count }}{% endif %}{% if preview %}

{{ preview }}{% endif %}

{% translate "Odpowiesz po zalogowaniu do serwisu." %}{% endblock %}{% block reason %}{% translate "Dostajesz tę wiadomość, bo ktoś napisał w Twoim wątku. Powiadomienia o wiadomościach możesz wyłączyć w ustawieniach konta." %}{% endblock %}
