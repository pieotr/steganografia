# Źródło publicznego pilotażu 50 obrazów

- Zbiór: **DIV2K**, validation HR, 100 źródłowych obrazów RGB PNG.
- Oficjalna strona: https://data.vision.ee.ethz.ch/cvl/DIV2K/
- Archiwum: https://data.vision.ee.ethz.ch/cvl/DIV2K/DIV2K_valid_HR.zip
- Rozmiar pobranego archiwum: `448993893` B.
- SHA-256 pobranego archiwum:
  `20dd31fd84d777bc1cf5d6b7654a3f569c0aec74458ae094122ad1d0489900fc`.
- Publikacja: E. Agustsson, R. Timofte, *NTIRE 2017 Challenge on Single Image
  Super-Resolution: Dataset and Study*, CVPR Workshops 2017.
  https://openaccess.thecvf.com/content_cvpr_2017_workshops/w12/papers/Agustsson_NTIRE_2017_Challenge_CVPR_2017_paper.pdf
- Warunki udostępnienia na stronie autorów: wyłącznie badania akademickie;
  prawa do poszczególnych zdjęć pozostają przy ich właścicielach.

Wybrana próba: 50 spośród 100 PNG części validation HR, seed `20261203`.
Wybór przez sortowanie SHA-256(seed + względna ścieżka), bez zmiany rozdzielczości.
Nie używamy wariantów LR ani JPEG-owych kopii z nieoficjalnych repozytoriów.
Dokładne nazwy, hashe źródeł i pikseli oraz podział próby są w `manifest.json`.
Lokalne archiwum i obrazy są ignorowane przez Git.

Autorzy zbierali fotografie z internetu i przetwarzali je do wspólnego
formatu. PNG opisuje format dystrybucji, nie dowodzi braku wcześniejszej
kompresji stratnej. Ten pilotaż porównuje czyste i stego wersje publicznych
PNG; nie pozwala wnioskować o wszystkich zdjęciach bezpośrednio z matrycy RAW.

Baza prywatna Immich nie jest używana w tym przebiegu. Wcześniejszy pilotaż
500 źródeł został przerwany przed ukończeniem przygotowania próby.

## Analiza 500 obrazów

- Źródło: **DIV2K train HR**, 800 publicznych PNG; wybór 500, seed `20261203`.
- Archiwum: https://data.vision.ee.ethz.ch/cvl/DIV2K/DIV2K_train_HR.zip
- SHA-256 pobranego archiwum:
  `9d0b9c463f6e35b6c62cc6a930ee2224f670b34c1df841a57670f9acf0f6c335`.
- Podział własnego eksperymentu: 200 wzorzec, 100 kalibracja, 200 test.
  Nazwa „train” w DIV2K odnosi się do oryginalnego zadania super-resolution;
  nie zastępuje podziału naszego eksperymentu steganalizy.
- Próbę 500 wybrano z innej części niż wcześniejszy pilotaż 50 (validation HR).
- Wszystkie warianty danego źródła pozostają w tej samej części eksperymentu.
- Warunki udostępnienia i ograniczenia pochodzenia fotografii są takie same
  jak opisane powyżej; prywatna baza Immich nie jest używana.
