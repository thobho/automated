"""Synthetic demo artists for the dev instance (E12, US-12.7; D57).

`seed_demo_artists()` creates ``demoNN@example.invalid`` accounts with varied basics, catalog
entries and 1-3 offers, gives each one a locally generated abstract poster and publishes the page
through the normal `profiles.publication` service. Everything is synthetic: no real people, no
photos of people, no AI text and no external assets. The posters are drawn with Pillow in the
artist's page-theme colours and contain only shapes and the artist's initials.

The function is idempotent: it fills only what is missing and never overwrites what an artist
changed. `manage.py seed` refuses to run when `DEMO_DATA_ENABLED` is off (production).
"""

import io
from dataclasses import dataclass

from django.contrib.auth import get_user_model
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFont

from apps.accounts import services as accounts
from apps.catalog import services as catalog
from apps.core import media, uploads
from apps.core.regions import Voivodeship
from apps.profiles.themes import THEME_TOKENS, Theme
from apps.trust import services as trust
from apps.trust.models import LegalDocument

from . import services
from .models import (
    Artist,
    ArtistType,
    Audience,
    Material,
    MaterialKind,
    Orientation,
    PublicationStatus,
    ScanStatus,
)

DEMO_DOMAIN = accounts.SEED_DOMAIN
DEMO_COUNT = 16
POSTER_WIDTH = 800
POSTER_HEIGHT = 600


@dataclass(frozen=True)
class DemoOffer:
    title: str
    description: str
    age_from: int
    age_to: int
    duration_minutes: int
    price_pln: int

    def as_data(self) -> dict:
        return {
            "title": self.title,
            "description": self.description,
            "age_from": self.age_from,
            "age_to": self.age_to,
            "duration_minutes": self.duration_minutes,
            "price_pln": self.price_pln,
            "price_on_request": False,
        }


@dataclass(frozen=True)
class DemoArtist:
    number: int
    name: str
    artist_type: str
    city: str
    voivodeships: tuple[str, ...]
    audiences: tuple[str, ...]
    topics: tuple[str, ...]
    forms: tuple[str, ...]
    theme: str
    tagline: str
    about: str
    for_schools: str
    facts: tuple[str, ...]
    faq: tuple[tuple[str, str], ...]
    offers: tuple[DemoOffer, ...]

    @property
    def email(self) -> str:
        return f"demo{self.number:02d}@{DEMO_DOMAIN}"

    @property
    def initials(self) -> str:
        words = self.name.replace("„", " ").replace("”", " ").replace('"', " ").split()
        letters = [word[0] for word in words if word and word[0].isalpha()]
        return "".join(letters[:2]).upper()

    @property
    def alt_text(self) -> str:
        return (
            f"Abstrakcyjny plakat {self.name} z inicjałami {self.initials} "
            "i geometrycznymi kształtami"
        )

    def basics(self) -> dict:
        return {
            "artist_type": self.artist_type,
            "name": self.name,
            "city": self.city,
            "voivodeships": list(self.voivodeships),
            "audiences": list(self.audiences),
        }

    def content(self) -> dict:
        return {
            "tagline": self.tagline,
            "facts": list(self.facts),
            "about": self.about,
            "for_schools": self.for_schools,
            "faq": [{"question": q, "answer": a} for q, a in self.faq],
        }


def _offer(title, description, age_from, age_to, duration, price) -> DemoOffer:
    return DemoOffer(title, description, age_from, age_to, duration, price)


DEMO_ARTISTS: tuple[DemoArtist, ...] = (
    DemoArtist(
        number=1,
        name="Teatr Cieni „Lampion”",
        artist_type=ArtistType.THEATRE,
        city="Wrocław",
        voivodeships=(Voivodeship.DOLNOSLASKIE, Voivodeship.MALOPOLSKIE),
        audiences=(Audience.KINDERGARTEN, Audience.GRADES_0_3),
        topics=("emocje", "hejt"),
        forms=("spektakl", "warsztaty"),
        theme=Theme.BURGUNDY_LIGHT,
        tagline="Cień, światło i historie, które zostają w pamięci",
        about=(
            "Tworzymy spektakle cieni dla najmłodszych. Każde przedstawienie powstaje z prostych "
            "materiałów: papieru, tkanin i światła, dzięki czemu dzieci widzą, jak z niczego "
            "rodzi się teatr.\n\nPo spektaklu zapraszamy do krótkiej zabawy, w której każdy może "
            "spróbować swoich sił za parawanem."
        ),
        for_schools=(
            "Gramy w salach z możliwością zaciemnienia. Potrzebujemy około 30 minut na "
            "przygotowanie i dostępu do jednego gniazdka."
        ),
        facts=("Czas: 45 minut", "Wiek: 4–9 lat", "Warsztaty: 60 minut"),
        faq=(
            (
                "Czy spektakl wymaga zaciemnienia?",
                "Wystarczy możliwość zasłonięcia okien. Przywozimy własne parawany i lampy.",
            ),
        ),
        offers=(
            _offer(
                "Cień wędrującego domu",
                "Spektakl o domu, który szuka miejsca. Po przedstawieniu dzieci budują własne "
                "cienie z papieru.",
                4,
                9,
                45,
                850,
            ),
            _offer(
                "Warsztaty cieni: moja historia",
                "Uczestnicy tworzą krótką scenę cieni i prezentują ją grupie.",
                6,
                10,
                60,
                600,
            ),
        ),
    ),
    DemoArtist(
        number=2,
        name="Duet Smyczkowy „Nuta”",
        artist_type=ArtistType.MUSIC,
        city="Kraków",
        voivodeships=(Voivodeship.MALOPOLSKIE, Voivodeship.SLASKIE),
        audiences=(Audience.KINDERGARTEN, Audience.GRADES_0_3, Audience.FAMILIES),
        topics=("emocje",),
        forms=("pokaz", "warsztaty"),
        theme=Theme.CREAM_GREEN,
        tagline="Dwie smyczki, jedna opowieść",
        about=(
            "Duet skrzypiec i wiolonczeli gra muzykę, która opowiada. W programie są utwory "
            "znane dzieciom i krótkie improwizacje do wspólnego rytmu.\n\nMówimy o dźwiękach "
            "prostym językiem, bez egzaminu i bez publiczności, która musi siedzieć bez ruchu."
        ),
        for_schools=(
            "Potrzebujemy dwóch krzeseł bez podłokietników i przestrzeni na instrumenty. "
            "Akustyka sali wystarczy, nie używamy nagłośnienia."
        ),
        facts=("Czas: 30–45 minut", "Wiek: 3–9 lat", "Skład: 2 osoby"),
        faq=(
            (
                "Czy dzieci mogą dotknąć instrumentów?",
                "Tak, po koncercie pokazujemy skrzypce i wiolonczelę oraz pozwalamy spróbować "
                "smyczka.",
            ),
        ),
        offers=(
            _offer(
                "Koncert dla przedszkoli",
                "Krótki koncert z znanymi melodiami i wspólnym rytmem na zakończenie.",
                3,
                6,
                30,
                700,
            ),
            _offer(
                "Muzyczne spotkanie: skrzypce i wiolonczela",
                "Koncert z opowieścią o instrumentach i krótką rozmową z dziećmi.",
                5,
                9,
                45,
                900,
            ),
            _offer(
                "Warsztaty rytmiczne",
                "Uczestnicy grają na ciałach i prostych instrumentach, tworząc wspólny utwór.",
                6,
                10,
                60,
                650,
            ),
        ),
    ),
    DemoArtist(
        number=3,
        name="Pracownia Ceramiki „Glina”",
        artist_type=ArtistType.WORKSHOPS,
        city="Poznań",
        voivodeships=(Voivodeship.WIELKOPOLSKIE, Voivodeship.LUBUSKIE),
        audiences=(Audience.GRADES_4_6, Audience.GRADES_7_8),
        topics=("ekologia",),
        forms=("warsztaty",),
        theme=Theme.NAVY_GOLD,
        tagline="Od bryły gliny do własnego naczynia",
        about=(
            "Prowadzimy warsztaty ceramiki, w których każdy uczestnik wykonuje własne naczynie. "
            "Pracujemy metodą wałeczków i formowania w dłoniach, bez koła i bez specjalistycznej "
            "pracowni.\n\nMówimy też o tym, skąd bierze się glina i jak dbać o zasoby, których "
            "używamy."
        ),
        for_schools=(
            "Przywozimy glinę, deski, narzędzia i fartuchy. Potrzebujemy sali z dostępem do wody "
            "oraz miejsca na wyschnięcie prac."
        ),
        facts=("Czas: 90–120 minut", "Wiek: 9–15 lat", "Materiały: zapewniamy"),
        faq=(
            (
                "Czy prace można zabrać tego samego dnia?",
                "Naczynia schną i są wypalane później. Odbiór ustalamy ze szkołą po wypale.",
            ),
        ),
        offers=(
            _offer(
                "Warsztaty ceramiki: naczynie z gliny",
                "Każdy uczestnik lepi własne naczynie i poznaje podstawy pracy z gliną.",
                9,
                13,
                90,
                950,
            ),
            _offer(
                "Glina i recykling",
                "Warsztat o materiałach naturalnych i ponownym użyciu: od gliny do codziennych "
                "przedmiotów.",
                11,
                15,
                120,
                1100,
            ),
        ),
    ),
    DemoArtist(
        number=4,
        name="Iluzjonista Pan Zając",
        artist_type=ArtistType.ILLUSION,
        city="Łódź",
        voivodeships=(Voivodeship.LODZKIE, Voivodeship.MAZOWIECKIE),
        audiences=(Audience.GRADES_0_3, Audience.FAMILIES),
        topics=("bezpieczenstwo",),
        forms=("pokaz",),
        theme=Theme.CORAL_DARK,
        tagline="Magia blisko widza, bez wielkiej sceny",
        about=(
            "Pokaz iluzji dla dzieci, w którym sztuczki dzieją się na wyciągnięcie ręki. "
            "Widzowie pomagają, ale nikt nie jest wywoływany na scenę wbrew sobie.\n\nKażdy trik "
            "kończy się krótkim wyjaśnieniem, że magia to wprawne dłonie i uważne oko."
        ),
        for_schools=(
            "Wystarczy sala z wolnym przejściem między rzędami. Nie używamy ognia ani ostrych "
            "przedmiotów."
        ),
        facts=("Czas: 40–45 minut", "Wiek: 5–10 lat", "Bez ognia"),
        faq=(
            (
                "Czy pokaz jest głośny?",
                "Nie. Pracujemy bez wzmacniacza i bez nagłych dźwięków.",
            ),
        ),
        offers=(
            _offer(
                "Magia blisko widza",
                "Pokaz iluzji z udziałem publiczności i krótkim wyjaśnieniem każdej sztuczki.",
                5,
                10,
                45,
                1000,
            ),
            _offer(
                "Bezpieczne sztuczki",
                "Pokaz połączony z rozmową o tym, jak odróżnić magię od niebezpiecznych prób.",
                6,
                10,
                40,
                800,
            ),
        ),
    ),
    DemoArtist(
        number=5,
        name="Nauka w Ruchu",
        artist_type=ArtistType.SCIENCE_SHOW,
        city="Lublin",
        voivodeships=(Voivodeship.LUBELSKIE, Voivodeship.PODKARPACKIE),
        audiences=(Audience.GRADES_4_6, Audience.GRADES_7_8),
        topics=("ekologia", "bezpieczenstwo"),
        forms=("pokaz", "warsztaty"),
        theme=Theme.BURGUNDY_LIGHT,
        tagline="Eksperymenty, które można powtórzyć w klasie",
        about=(
            "Pokazujemy eksperymenty z wodą, powietrzem i ciśnieniem. Każde doświadczenie ma "
            "proste wyjaśnienie i bezpieczną wersję do powtórzenia w szkole.\n\nPo pokazie "
            "zostawiamy nauczycielowi kartę z opisem trzech doświadczeń i listą potrzebnych "
            "materiałów."
        ),
        for_schools=(
            "Do pokazu potrzebujemy stabilnego stołu i dostępu do wody. Wszystkie odczynniki są "
            "bezpieczne i przywożone przez nas."
        ),
        facts=("Czas: 45–90 minut", "Wiek: 9–15 lat", "Karta dla nauczyciela"),
        faq=(
            (
                "Czy pokaz wymaga specjalnej sali?",
                "Nie. Wystarczy sala lekcyjna z dostępem do wody i miejsce na stół demonstracyjny.",
            ),
        ),
        offers=(
            _offer(
                "Eksperymenty na scenie",
                "Duży pokaz doświadczeń z wodą, powietrzem i ciśnieniem.",
                9,
                13,
                60,
                1200,
            ),
            _offer(
                "Warsztaty: woda i energia",
                "Uczniowie w małych grupach wykonują doświadczenia i zapisują wnioski.",
                10,
                14,
                90,
                1000,
            ),
            _offer(
                "Pokaz: ciśnienie w akcji",
                "Krótszy pokaz poświęcony jednemu zjawisku, z pytaniami publiczności.",
                9,
                12,
                45,
                900,
            ),
        ),
    ),
    DemoArtist(
        number=6,
        name="Teatr Lalek „Sówka”",
        artist_type=ArtistType.THEATRE,
        city="Białystok",
        voivodeships=(Voivodeship.PODLASKIE, Voivodeship.MAZOWIECKIE),
        audiences=(Audience.KINDERGARTEN, Audience.GRADES_0_3),
        topics=("emocje",),
        forms=("spektakl",),
        theme=Theme.CREAM_GREEN,
        tagline="Małe lalki, wielkie historie",
        about=(
            "Spektakle lalkowe dla przedszkoli i młodszych klas. Lalki są wykonane ręcznie, a "
            "scenografia mieści się w dwóch walizkach.\n\nHistorie mówią o odwadze, samotności i "
            "o tym, że proszenie o pomoc jest w porządku."
        ),
        for_schools=(
            "Potrzebujemy jasnej sali i 20 minut na ustawienie parawanu. Spektakl gramy bez "
            "mikrofonów."
        ),
        facts=("Czas: 40 minut", "Wiek: 3–8 lat", "Scenografia: 2 walizki"),
        faq=(
            (
                "Czy po spektaklu można obejrzeć lalki?",
                "Tak, pokazujemy lalki i opowiadamy, jak powstały.",
            ),
        ),
        offers=(
            _offer(
                "Sówka i nocna przygoda",
                "Spektakl o małej sowie, która uczy się prosić o pomoc.",
                3,
                7,
                40,
                750,
            ),
            _offer(
                "Lalki w dłoniach – warsztat",
                "Uczestnicy poznają rodzaje lalek i animują krótką scenkę.",
                5,
                9,
                60,
                600,
            ),
        ),
    ),
    DemoArtist(
        number=7,
        name="Chór Szkolny „Rozśpiewani”",
        artist_type=ArtistType.MUSIC,
        city="Gdańsk",
        voivodeships=(Voivodeship.POMORSKIE, Voivodeship.WARMINSKO_MAZURSKIE),
        audiences=(Audience.GRADES_4_6, Audience.SECONDARY),
        topics=("hejt",),
        forms=("pokaz", "warsztaty"),
        theme=Theme.NAVY_GOLD,
        tagline="Głosy, które się słyszą i szanują",
        about=(
            "Chór młodzieżowy śpiewa repertuar współczesny i tradycyjny. Na spotkaniach mówimy "
            "też o tym, jak pracować w grupie bez wyśmiewania i oceniania.\n\nKoncert można "
            "połączyć z warsztatem dla klasy, która chce spróbować wspólnego śpiewu."
        ),
        for_schools=(
            "Do koncertu potrzebujemy 30 minut na próbę i krzesła dla chórzystów. Warsztat "
            "wymaga jednej sali dla klasy."
        ),
        facts=("Czas: 50–75 minut", "Wiek: 10–18 lat", "Skład: do 20 osób"),
        faq=(
            (
                "Czy można zamówić konkretny utwór?",
                "Tak, jeśli jest w naszym repertuarze. Prosimy o propozycję przy zgłoszeniu.",
            ),
        ),
        offers=(
            _offer(
                "Koncert: głosy razem",
                "Koncert chóru z krótkim wprowadzeniem o pracy zespołowej.",
                10,
                18,
                50,
                900,
            ),
            _offer(
                "Warsztat: śpiew bez oceniania",
                "Warsztat dla klasy o oddechu, słuchaniu i wspólnym śpiewie.",
                10,
                16,
                75,
                800,
            ),
        ),
    ),
    DemoArtist(
        number=8,
        name="Warsztaty Komiksu „Kadr”",
        artist_type=ArtistType.WORKSHOPS,
        city="Szczecin",
        voivodeships=(Voivodeship.ZACHODNIOPOMORSKIE, Voivodeship.LUBUSKIE),
        audiences=(Audience.GRADES_7_8, Audience.SECONDARY),
        topics=("hejt", "emocje"),
        forms=("warsztaty",),
        theme=Theme.CORAL_DARK,
        tagline="Historia w kadrach, którą tworzysz sam",
        about=(
            "Uczymy opowiadać komiksem. Zaczynamy od krótkiego ćwiczenia z kadrem, potem "
            "powstaje krótka historia o sobie albo o sprawie, która jest ważna dla klasy.\n\nNie "
            "oceniamy talentu plastycznego: liczy się pomysł i kolejność obrazów."
        ),
        for_schools=(
            "Przywozimy kartki, ołówki i flamastry. Potrzebujemy sali z ławkami do pracy w grupach."
        ),
        facts=("Czas: 90–180 minut", "Wiek: 12–18 lat", "Materiały: zapewniamy"),
        faq=(
            (
                "Czy trzeba umieć rysować?",
                "Nie. Pracujemy prostymi kształtami i sprawdzamy, czy historia jest czytelna.",
            ),
        ),
        offers=(
            _offer(
                "Komiks o sobie",
                "Krótka forma komiksowa o własnym doświadczeniu, bez konieczności zwierzeń.",
                12,
                16,
                90,
                850,
            ),
            _offer(
                "Kadr po kadrze: opowieść obrazem",
                "Warsztat o budowaniu napięcia i czytelności historii obrazkowej.",
                13,
                18,
                120,
                1000,
            ),
            _offer(
                "Zin w jeden dzień",
                "Całodniowy warsztat: od pomysłu do prostego zina klasowego.",
                14,
                18,
                180,
                1400,
            ),
        ),
    ),
    DemoArtist(
        number=9,
        name="Teatr Profilaktyczny „Most”",
        artist_type=ArtistType.THEATRE,
        city="Zielona Góra",
        voivodeships=(Voivodeship.LUBUSKIE, Voivodeship.WIELKOPOLSKIE),
        audiences=(Audience.GRADES_7_8, Audience.SECONDARY),
        topics=("uzaleznienia", "bezpieczenstwo"),
        forms=("spektakl", "warsztaty"),
        theme=Theme.BURGUNDY_LIGHT,
        tagline="Rozmowa o wyborach bez moralizowania",
        about=(
            "Spektakl o presji grupy i granicach, po którym zostaje przestrzeń na rozmowę. Nie "
            "pokazujemy używek ani nie straszymy: pokazujemy decyzje i ich konsekwencje.\n\nDo "
            "spektaklu dołączamy warsztat prowadzony według scenariusza uzgodnionego z "
            "pedagogiem szkolnym."
        ),
        for_schools=(
            "Spektakl mieści się w sali gimnastycznej lub auli. Warsztat prowadzimy w klasie z "
            "ustawionymi krzesłami w kręgu."
        ),
        facts=("Czas: 55–90 minut", "Wiek: 13–18 lat", "Konsultacja: pedagog"),
        faq=(
            (
                "Czy spektakl porusza trudne tematy?",
                "Tak, ale bez drastycznych scen. Po spektaklu jest czas na pytania i wsparcie "
                "nauczyciela.",
            ),
        ),
        offers=(
            _offer(
                "Most – spektakl o wyborach",
                "Spektakl o presji grupy, granicach i odpowiedzialności za siebie.",
                13,
                18,
                55,
                1100,
            ),
            _offer(
                "Warsztat: rozmowa o granicach",
                "Warsztat dla klasy po spektaklu, prowadzony metodami aktywnymi.",
                13,
                18,
                90,
                950,
            ),
        ),
    ),
    DemoArtist(
        number=10,
        name="Zespół Folklorystyczny „Kłos”",
        artist_type=ArtistType.MUSIC,
        city="Rzeszów",
        voivodeships=(Voivodeship.PODKARPACKIE, Voivodeship.MALOPOLSKIE),
        audiences=(Audience.KINDERGARTEN, Audience.GRADES_0_3, Audience.FAMILIES),
        topics=("ekologia",),
        forms=("pokaz", "warsztaty"),
        theme=Theme.CREAM_GREEN,
        tagline="Taniec, muzyka i materiał z pola",
        about=(
            "Zespół gra i tańczy muzykę regionalną. Pokazujemy instrumenty ludowe i tłumaczymy, "
            "z czego są zrobione.\n\nW warsztacie uczestnicy tworzą proste instrumenty z "
            "naturalnych materiałów i uczą się jednej przyśpiewki."
        ),
        for_schools=(
            "Do pokazu potrzebujemy przestrzeni do tańca. Warsztat odbywa się w jednej sali z "
            "dostępem do wody."
        ),
        facts=("Czas: 45–60 minut", "Wiek: 4–10 lat", "Skład: 8 osób"),
        faq=(
            (
                "Czy pokaz jest interaktywny?",
                "Tak, publiczność klaska, odpowiada i próbuje prostych kroków.",
            ),
        ),
        offers=(
            _offer(
                "Tańce i przyśpiewki",
                "Pokaz tańca i muzyki regionalnej z krótkim wprowadzeniem.",
                4,
                10,
                45,
                800,
            ),
            _offer(
                "Warsztat: instrumenty z natury",
                "Uczestnicy budują proste instrumenty i grają wspólnie jeden utwór.",
                6,
                10,
                60,
                650,
            ),
        ),
    ),
    DemoArtist(
        number=11,
        name="Pracownia Animacji „Kredka”",
        artist_type=ArtistType.WORKSHOPS,
        city="Katowice",
        voivodeships=(Voivodeship.SLASKIE, Voivodeship.OPOLSKIE),
        audiences=(Audience.GRADES_0_3, Audience.GRADES_4_6),
        topics=("emocje", "ekologia"),
        forms=("warsztaty",),
        theme=Theme.CORAL_DARK,
        tagline="Ruch, który powstaje klatka po klatce",
        about=(
            "Uczymy animacji poklatkowej prostymi metodami: tabletem, plasteliną i kartką. "
            "Każda grupa tworzy kilkusekundową scenę.\n\nRozmawiamy też o tym, ile pracy kryje "
            "się w jednej sekundzie filmu."
        ),
        for_schools=(
            "Potrzebujemy przyciemnionej sali i stołu do ustawienia planu. Tablety przywozimy "
            "własne."
        ),
        facts=("Czas: 90–120 minut", "Wiek: 7–12 lat", "Tablety: zapewniamy"),
        faq=(
            (
                "Czy powstały film można dostać?",
                "Tak, wysyłamy go szkole po warsztacie.",
            ),
        ),
        offers=(
            _offer(
                "Animacja poklatkowa od zera",
                "Warsztat, w którym grupa tworzy krótką animację plastelinową.",
                7,
                12,
                120,
                1000,
            ),
            _offer(
                "Bohater z plasteliny",
                "Krótszy warsztat o tworzeniu postaci i pierwszych klatek animacji.",
                6,
                10,
                90,
                800,
            ),
        ),
    ),
    DemoArtist(
        number=12,
        name="Teatr Ognia „Iskra”",
        artist_type=ArtistType.OTHER,
        city="Kielce",
        voivodeships=(Voivodeship.SWIETOKRZYSKIE, Voivodeship.MAZOWIECKIE),
        audiences=(Audience.GRADES_7_8, Audience.SECONDARY, Audience.FAMILIES),
        topics=("bezpieczenstwo",),
        forms=("pokaz",),
        theme=Theme.NAVY_GOLD,
        tagline="Ogień pod kontrolą, widowisko z zasadami",
        about=(
            "Pokaz ogniowy przygotowany z myślą o szkolnych festynach. Każdy element jest "
            "omówiony z organizatorem, a strefa bezpieczeństwa ma jasno wyznaczone granice.\n\n"
            "Na początku tłumaczymy, dlaczego nie wolno powtarzać tych sztuczek samodzielnie."
        ),
        for_schools=(
            "Potrzebujemy utwardzonego placu i 15 metrów wolnej przestrzeni. Pokaz wymaga zgody "
            "organizatora i sprawdzenia warunków atmosferycznych."
        ),
        facts=("Czas: 30 minut", "Wiek: 12–18 lat", "Miejsce: plac"),
        faq=(
            (
                "Czy pokaz odbywa się w sali?",
                "Nie. Gramy wyłącznie na zewnątrz, na utwardzonym terenie.",
            ),
        ),
        offers=(
            _offer(
                "Pokaz ognia z zasadami bezpieczeństwa",
                "Widowisko ogniowe z omówieniem zasad i wyraźną strefą bezpieczeństwa.",
                12,
                18,
                30,
                1300,
            ),
            _offer(
                "Warsztat: światło i ruch",
                "Bezpieczny warsztat o świetle i ruchu, bez ognia, z rekwizytami LED.",
                12,
                18,
                60,
                900,
            ),
        ),
    ),
    DemoArtist(
        number=13,
        name="Opowieści z Walizki",
        artist_type=ArtistType.THEATRE,
        city="Olsztyn",
        voivodeships=(Voivodeship.WARMINSKO_MAZURSKIE, Voivodeship.POMORSKIE),
        audiences=(Audience.KINDERGARTEN, Audience.GRADES_0_3, Audience.FAMILIES),
        topics=("hejt", "emocje"),
        forms=("spektakl", "warsztaty"),
        theme=Theme.BURGUNDY_LIGHT,
        tagline="Bajki, które mieszczą się w jednej walizce",
        about=(
            "Opowiadamy bajki bez sceny i bez prądu. Wystarczy walizka z rekwizytami i krąg "
            "słuchaczy.\n\nHistorie dobieramy do wieku grupy, a po każdej rozmawiamy o tym, co "
            "czuły postacie i co można zrobić inaczej."
        ),
        for_schools=(
            "Potrzebujemy tylko sali i krzeseł w kręgu. Spektakl można zagrać także w bibliotece "
            "lub świetlicy."
        ),
        facts=("Czas: 30–60 minut", "Wiek: 3–10 lat", "Bez prądu"),
        faq=(
            (
                "Czy można wybrać temat bajki?",
                "Tak, spośród naszych historii. Temat ustalamy przed spotkaniem.",
            ),
        ),
        offers=(
            _offer(
                "Walizka pełna bajek",
                "Spektakl opowiadany z rekwizytami, z krótką rozmową po każdej historii.",
                3,
                8,
                40,
                700,
            ),
            _offer(
                "Opowiedz mi swoją historię",
                "Warsztat opowiadania dla dzieci, bez pisania i bez oceniania.",
                6,
                10,
                60,
                600,
            ),
            _offer(
                "Bajki na dobry początek",
                "Krótkie historie na powitanie dnia lub zakończenie tygodnia.",
                3,
                7,
                30,
                550,
            ),
        ),
    ),
    DemoArtist(
        number=14,
        name="Muzyka na Żywo „Akord”",
        artist_type=ArtistType.MUSIC,
        city="Toruń",
        voivodeships=(Voivodeship.KUJAWSKO_POMORSKIE, Voivodeship.POMORSKIE),
        audiences=(Audience.GRADES_4_6, Audience.SECONDARY, Audience.FAMILIES),
        topics=("uzaleznienia",),
        forms=("pokaz",),
        theme=Theme.CREAM_GREEN,
        tagline="Koncert i rozmowa o tym, co nas napędza",
        about=(
            "Gramy akustyczny koncert i rozmawiamy o muzyce bez używek. Zespół opowiada o "
            "próbach, porażkach i o tym, jak szukać wsparcia.\n\nNie moralizujemy: dzielimy się "
            "własnym doświadczeniem i zostawiamy czas na pytania."
        ),
        for_schools=(
            "Potrzebujemy sali z dostępem do prądu i 30 minut na próbę dźwięku. Możemy zagrać "
            "także w auli bez sceny."
        ),
        facts=("Czas: 45–60 minut", "Wiek: 11–18 lat", "Skład: 4 osoby"),
        faq=(
            (
                "Czy koncert jest głośny?",
                "Gramy akustycznie, na poziomie rozmowy. W razie potrzeby ściszamy.",
            ),
        ),
        offers=(
            _offer(
                "Koncert akustyczny",
                "Koncert z opowieścią o drodze zespołu i wyborach bez używek.",
                11,
                18,
                60,
                1000,
            ),
            _offer(
                "Muzyka bez używek – spotkanie",
                "Krótsze spotkanie z muzyką i rozmową dla jednej lub dwóch klas.",
                12,
                18,
                45,
                800,
            ),
        ),
    ),
    DemoArtist(
        number=15,
        name="Edukacja przez Sztukę",
        artist_type=ArtistType.WORKSHOPS,
        city="Opole",
        voivodeships=(
            Voivodeship.OPOLSKIE,
            Voivodeship.DOLNOSLASKIE,
            Voivodeship.SLASKIE,
        ),
        audiences=(Audience.GRADES_4_6, Audience.GRADES_7_8),
        topics=("ekologia", "emocje"),
        forms=("warsztaty", "spektakl"),
        theme=Theme.CORAL_DARK,
        tagline="Trudne tematy w bezpiecznej formie",
        about=(
            "Prowadzimy warsztaty teatralne o emocjach, konfliktach i odpowiedzialności za "
            "wspólne przestrzenie. Punktem wyjścia jest krótka scena, nie wykład.\n\nMetody "
            "dobieramy do grupy i konsultujemy scenariusz z wychowawcą."
        ),
        for_schools=(
            "Potrzebujemy sali z wolną przestrzenią do pracy w kręgu. Warsztat nie wymaga "
            "sprzętu ani strojów."
        ),
        facts=("Czas: 90–120 minut", "Wiek: 10–15 lat", "Scenariusz: konsultacja"),
        faq=(
            (
                "Czy warsztat wymaga zwierzeń?",
                "Nie. Pracujemy na scenach i przykładach, nikt nie musi mówić o sobie.",
            ),
        ),
        offers=(
            _offer(
                "Sztuka mówi o emocjach",
                "Warsztat teatralny o nazywaniu emocji i szukaniu wsparcia.",
                10,
                13,
                90,
                900,
            ),
            _offer(
                "Teatr forum w klasie",
                "Uczniowie odgrywają trudną sytuację i wspólnie szukają rozwiązań.",
                12,
                15,
                120,
                1100,
            ),
        ),
    ),
    DemoArtist(
        number=16,
        name="Teatr Małego Widza",
        artist_type=ArtistType.THEATRE,
        city="Warszawa",
        voivodeships=(Voivodeship.MAZOWIECKIE, Voivodeship.LODZKIE),
        audiences=(Audience.KINDERGARTEN, Audience.GRADES_0_3),
        topics=("emocje", "bezpieczenstwo"),
        forms=("spektakl",),
        theme=Theme.NAVY_GOLD,
        tagline="Pierwszy teatr bez strachu i hałasu",
        about=(
            "Spektakle dla dzieci, które po raz pierwszy spotykają się z teatrem. Gramy blisko "
            "widza, spokojnym głosem i bez nagłych zmian światła.\n\nPo spektaklu można zostać "
            "chwilę dłużej, obejrzeć rekwizyty i zadać pytanie."
        ),
        for_schools=(
            "Potrzebujemy jasnej sali i 20 minut na przygotowanie. Spektakl jest dostosowany do "
            "dzieci, które boją się głośnych dźwięków."
        ),
        facts=("Czas: 35–40 minut", "Wiek: 3–8 lat", "Bez głośnych dźwięków"),
        faq=(
            (
                "Czy dzieci mogą wejść i wyjść w trakcie?",
                "Tak. Sala ma wolne przejście, a nauczyciel może wyjść z dzieckiem bez "
                "przerywania spektaklu.",
            ),
        ),
        offers=(
            _offer(
                "Pierwszy raz w teatrze",
                "Spokojny spektakl wprowadzający najmłodsze dzieci w świat teatru.",
                3,
                6,
                35,
                700,
            ),
            _offer(
                "Spektakl: blisko i bezpiecznie",
                "Spektakl o odwadze i proszeniu o pomoc, z możliwością rozmowy po przedstawieniu.",
                4,
                8,
                40,
                750,
            ),
        ),
    ),
)


def _catalog_entries(spec: DemoArtist, kind: str) -> list:
    slugs = spec.topics if kind == catalog.EntryKind.TOPIC else spec.forms
    return [entry for entry in catalog.active_entries(kind) if entry.slug in slugs]


def _poster_bytes(spec: DemoArtist) -> bytes:
    """A deterministic abstract poster: shapes and the initials in the page-theme colours."""
    tokens = THEME_TOKENS[spec.theme]
    image = Image.new("RGB", (POSTER_WIDTH, POSTER_HEIGHT), tokens["paper"])
    draw = ImageDraw.Draw(image, "RGBA")

    def colour(token: str, alpha: int = 255) -> tuple[int, int, int, int]:
        value = tokens[token].lstrip("#")
        return (*(int(value[i : i + 2], 16) for i in (0, 2, 4)), alpha)

    draw.rectangle(
        (0, POSTER_HEIGHT * 0.62, POSTER_WIDTH, POSTER_HEIGHT),
        fill=colour("band"),
    )
    for index in range(5):
        radius = 70 + (spec.number * 37 + index * 53) % 120
        x = (spec.number * 97 + index * 211) % POSTER_WIDTH - radius // 2
        y = (spec.number * 61 + index * 127) % int(POSTER_HEIGHT * 0.7) - radius // 2
        alpha = (35, 55, 80)[(spec.number + index) % 3]
        draw.ellipse(
            (x, y, x + radius, y + radius),
            fill=colour("accent", alpha),
        )
    draw.line(
        (0, POSTER_HEIGHT * 0.58, POSTER_WIDTH, POSTER_HEIGHT * 0.28),
        fill=colour("line"),
        width=10,
    )
    ring = 230
    draw.ellipse(
        (POSTER_WIDTH - ring - 40, 40, POSTER_WIDTH - 40, ring + 40),
        outline=colour("heading"),
        width=12,
    )

    font = ImageFont.load_default(size=230)
    left, top, right, bottom = draw.textbbox((0, 0), spec.initials, font=font)
    x = (POSTER_WIDTH - (right - left)) // 2 - left
    y = int(POSTER_HEIGHT * 0.52) - (bottom - top) // 2 - top
    draw.text((x + 6, y + 6), spec.initials, font=font, fill=colour("paper"))
    draw.text((x, y), spec.initials, font=font, fill=colour("accent"))

    output = io.BytesIO()
    image.save(output, format="PNG", optimize=True)
    return output.getvalue()


def _store_poster(artist: Artist, spec: DemoArtist) -> Material:
    """Store the generated poster through the upload helper and create a ready photo material."""
    stored = uploads.store_upload(
        io.BytesIO(_poster_bytes(spec)), kind="photo", visibility="private"
    )
    try:
        return Material.objects.create(
            artist=artist,
            kind=MaterialKind.PHOTO,
            status=ScanStatus.READY,
            storage_key=stored.key,
            content_type=stored.content_type,
            size=stored.size,
            original_name=f"demo{spec.number:02d}-plakat.png",
            alt_text=spec.alt_text,
            width=POSTER_WIDTH,
            height=POSTER_HEIGHT,
            orientation=Orientation.LANDSCAPE,
            scanned_at=timezone.now(),
        )
    except Exception:
        media.private_storage().delete(stored.key)
        raise


def _ensure_offers(artist: Artist, spec: DemoArtist) -> int:
    if services.has_offers(artist):
        return 0
    for offer in spec.offers:
        services.create_offer(artist, offer.as_data())
    return len(spec.offers)


def _ensure_photo(artist: Artist, spec: DemoArtist) -> int:
    if Material.objects.filter(artist=artist, kind=MaterialKind.PHOTO).exists():
        return 0
    _store_poster(artist, spec)
    return 1


def _ensure_statements(artist: Artist) -> None:
    if not trust.has_child_protection_statement(artist):
        trust.make_statement(artist, LegalDocument.Kind.CHILD_PROTECTION)
    from apps.profiles.inputs import materials_allowed

    if not materials_allowed(artist):
        trust.make_statement(artist, LegalDocument.Kind.MATERIAL_RIGHTS)


def _ensure_page(artist: Artist, spec: DemoArtist) -> int:
    from apps.profiles import pages
    from apps.profiles.models import PageVersion

    if pages.current_version(artist) is not None:
        return 0
    pages.create_synthetic_version(artist, spec.content(), PageVersion.Source.EDITED)
    return 1


def _ensure_published(artist: Artist) -> int:
    from apps.profiles import publication
    from apps.profiles.models import PublishedPage

    if artist.publication_status == PublicationStatus.WITHDRAWN:
        return 0  # the artist took the page down: the seed does not republish it (as D137)
    if artist.publication_status == PublicationStatus.PUBLISHED:
        if PublishedPage.objects.filter(artist=artist).exists():
            return 0
        publication.update_published(artist)
        return 1
    publication.publish(artist, notify_email=False)
    return 1


def seed_demo_artists() -> int:
    """Create or complete the 16 synthetic demo artists. Returns how many artists were new.

    Safe to run twice: only missing pieces are added, so a second run changes nothing.
    """
    user_model = get_user_model()
    created = 0
    for spec in DEMO_ARTISTS:
        user, user_created = user_model.objects.get_or_create(
            email=spec.email, defaults={"full_name": spec.name}
        )
        if user_created:
            user.set_unusable_password()
            user.save(update_fields=["password"])
        if user.is_staff or user.is_superuser:
            continue
        artist, artist_created = Artist.objects.get_or_create(
            user=user, defaults={"name": spec.name}
        )
        if artist_created:
            created += 1
        if artist_created or not services.basics_complete(artist):
            services.save_basics(user, spec.basics())
        if not artist.theme:
            from apps.profiles import services as profile_services

            profile_services.set_theme(artist, spec.theme)
        for kind in (catalog.EntryKind.TOPIC, catalog.EntryKind.FORM):
            if not catalog.ArtistEntry.objects.filter(artist=artist, entry__kind=kind).exists():
                catalog.set_artist_entries(artist, kind, _catalog_entries(spec, kind))
        _ensure_offers(artist, spec)
        _ensure_photo(artist, spec)
        _ensure_statements(artist)
        _ensure_page(artist, spec)
        _ensure_published(artist)
    return created


def demo_artists() -> list[Artist]:
    """The demo artists that exist now (ordered by their number)."""
    return list(
        Artist.objects.filter(user__email__in=[spec.email for spec in DEMO_ARTISTS]).order_by(
            "user__email"
        )
    )
