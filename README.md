# Apex MC Launcher

Nowoczesny, ciemny launcher do Minecrafta łączący najlepsze cechy **Prism Launchera** (niezależne instancje, import modpacków, zarządzanie modami, logi/diagnostyka) oraz **Lunar Clienta** (elegancki ciemny interfejs PvP, gotowe presety optymalizacyjne, szybkie włączanie/wyłączanie modów).

Stworzony w Pythonie (CustomTkinter, minecraft-launcher-lib, requests, psutil).

## Funkcje

**System instancji (jak Prism Launcher)**
- Każda instancja ma własny, odizolowany folder `instances/<nazwa>/` oraz plik `instance.json` (wersja MC, loader, RAM, flagi JVM, rozdzielczość, ścieżka do Javy).
- Tworzenie, edycja, duplikowanie i usuwanie instancji.
- Loadery: Vanilla i Fabric.
- Popularne wersje MC: `1.8.9`, `1.16.5`, `1.20.4`, `1.21.1`, `1.21.4` + odświeżanie listy wersji z serwerów Mojang.

**Menedżer modów i modpacków (Modrinth API)**
- Wyszukiwarka modów po API Modrinth z filtrowaniem po wersji MC i loaderze instancji.
- Zarządzanie zainstalowanymi modami: przełącznik Włącz/Wyłącz (zmiana `.jar` ↔ `.jar.disabled`), usuwanie.
- Przycisk „Zainstaluj Pakiet PvP / FPS” — Sodium, Lithium, FerriteCore, EntityCulling, ImmediatelyFast, AppleSkin, Mod Menu (+ fabric-api).
- Import modpacków `.mrpack` (Modrinth) — rozpakowanie i pobranie zależności do nowej instancji.

**Środowisko Java i diagnostyka (jak Prism Launcher)**
- Automatyczne wykrywanie zainstalowanych wersji Java (`java -version`, skanowanie standardowych ścieżek Windows) + ręczny wybór `javaw.exe`.
- Zakładka Logi: podgląd na żywo wyjścia z gry, kopiowanie logów, czyszczenie.

**Ustawienia PvP i profile (jak Lunar Client)**
- Ciemny, nowoczesny dashboard: lewy pasek nawigacji (Graj, Instancje, Mody, Konta/Profile, Logi, Ustawienia).
- System kont offline (wiele nicków, szybkie przełączanie).
- Suwak RAM-u z automatycznym ograniczeniem do bezpiecznej ilości (psutil), wybór rozdzielczości okna, przełącznik Aikar's Flags / G1GC pod stabilne FPS.
- Wielowątkowe pobieranie z paskiem postępu — UI się nie zamraża.

### Nowe funkcje interfejsu
- Podwójne kliknięcie (double-click) na instancję w liście uruchamia grę natychmiast
- Wskazówka w kontekście przycisku "Wybierz i graj" w głównym menu

### Ulepszenia interfejsu
- Ciemny, nowoczesny motyw z zaawansowaną paletą kolorów
- Płynne przejścia stron z efektem fade (przejścia między zakładkami trwają 200ms)
- Animowane przyciski i karty z reakcją na najechanie myszką
- Zbalansowane kontrasty dla lepszej czytelności w ciemnym motywie

## Wymagania

- Python 3.10+
- Java zainstalowana w systemie (odpowiednia dla wybranej wersji Minecrafta)

## Instalacja i uruchomienie

```powershell
# 1. Wejdź do folderu projektu
cd D:\dev\ai-sandbox\apex-mc-launcher

# 2. Utwórz i aktywuj środowisko wirtualne (opcjonalnie, zalecane)
python -m venv .venv
.venv\Scripts\Activate.ps1

# 3. Zainstaluj zależności
pip install -r requirements.txt

# 4. Uruchom launcher
python main.py
```

Lub jedną linią w PowerShellu:
```powershell
python -m venv .venv; .\.venv\Scripts\pip.exe install -r requirements.txt; .\.venv\Scripts\python.exe main.py
```

## Uruchomienie testów jednostkowych

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
(bez wirtualnego środowiska: `python -m pytest -v`)

## Struktura projektu

```
apex-mc-launcher/
├── main.py            # Główna aplikacja (kończy się app.mainloop())
├── requirements.txt   # Zależności Pythona
├── .gitignore         # Pliki ignorowane przez Git
├── README.md          # Ten plik
├── instances/         # Izolowane foldery instancji (tworzone automatycznie)
├── minecraft_data/    # Pobrane wersje Minecrafta
├── cache/             # Tymczasowe pliki
├── accounts.json      # Konta offline
├── settings.json      # Ustawienia aplikacji
├── launcher.log       # Logi (opcjonalny plik)
└── tests/
    └── test_launcher.py   # Testy jednostkowe (pytest)
```

## Uwagi

- Launcher działa w trybie offline (konta z nickiem). Logowanie Microsoft/OAuth nie zostało zaimplementowane w tej wersji.
- Uruchomienie gry wymaga zainstalowanej Javy zgodnej z wersją Minecrafta (np. Java 8 dla 1.8.9, Java 21 dla 1.21.x).
- Wszystkie błędy są wypisywane w konsoli — aplikacja nie połyka wyjątków w try/except.
