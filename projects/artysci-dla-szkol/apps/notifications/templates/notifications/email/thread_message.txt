{% extends "notifications/email/base.txt" %}{% load i18n %}{% block body %}{% translate "W wątku zapytania jest nowa wiadomość od drugiej strony. Przeczytasz ją i odpowiesz po zalogowaniu do serwisu." %}{% if preview %}

{{ preview }}{% endif %}{% endblock %}{% block reason %}{% translate "Dostajesz tę wiadomość, bo ktoś napisał w Twoim wątku. Powiadomienia o wiadomościach możesz wyłączyć w ustawieniach konta." %}{% endblock %}
