# Recap — İç ağ kurulumu

Bu klasörde her şey var. İnternet gerekmez.

```
recap-image.tar       Docker imajı
docker-compose.yml    Çalıştırma dosyası
.env.example          Ayarlar şablonu
config/config.yaml    Detaylı ayarlar
prompts/              LLM prompt'ları (düzenlenebilir)
certs/                Güvenilecek sertifikalar buraya
exports/              Özetler, bloglar, transkriptler buraya yazılır
```

## 1. İmajı yükle
```bash
docker load -i recap-image.tar
```

## 2. Ayarları yap
```bash
cp .env.example .env
echo "RECAP_UID=$(id -u)" >> .env
```
`.env` içinde doldur:
- `RECAP__STT__BASE_URL`, `RECAP__STT__MODEL`: Whisper vLLM adresi ve `--served-model-name`
- `RECAP__LLM__BASE_URL`, `RECAP__LLM__MODEL`: LLM vLLM adresi ve `--served-model-name`
- `RECAP__CONFLUENCE__BASE_URL`, `RECAP__CONFLUENCE__TOKEN`, `RECAP__CONFLUENCE__DEFAULT_SPACE`

## 3. Sertifikalar
İç CA'yı (kök ve gerekirse ara sertifika) ya da self-signed sunucu sertifikasını `certs/` klasörüne kopyala. `.pem`, `.crt`, `.cer` ve `.der` dosyalarının hepsi olur.

## 4. Başlat
```bash
docker compose up -d
docker compose logs -f
```
Logda `Trusting N extra certificate file(s)` satırı güvenilen sertifikaları gösterir.

Tarayıcıda `http://<sunucu>:8080` adresini aç. Sağ üstteki STT / LLM / Confluence noktaları yeşil olmalı. Kırmızıysa üzerine gelince hatayı gösterir.

## Sık işler
- Ayar veya sertifika değişince: `docker compose restart`
- Prompt değişince yeniden başlatma gerekmez. Değişiklik bir sonraki işte kullanılır.
- Yeni sürüm: yeni `recap-image.tar` gelince `docker load -i recap-image.tar && docker compose up -d`
- Durdur: `docker compose down` (veriler `recap-data` volume'ünde ve `exports/` klasöründe kalır)
