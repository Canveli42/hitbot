# Hitbot

Hitbot, bir alan adının belirlediğiniz anahtar kelimelerle Google’ın ilk sonuç sayfasında görünüp görünmediğini kontrol eden Türkçe bir paneldir. Arama sonucunu, bulunduğu sırayı ve isteğe bağlı olarak aynı sitede kontrol edilen sayfaları kaydeder. FastAPI, SQLite ve Playwright kullanır.

## İlk kurulum

Linux, Git, Docker Engine ve Docker Compose gerekir. Sunucuda `/usr/share/zoneinfo/Europe/Istanbul` dosyası bulunmalıdır.

```bash
git clone https://github.com/Canveli42/hitbot.git
cd hitbot
install -m 600 .env.example .env
sudo install -d -m 700 -o 1000 -g 1000 data
```

1. `.env` dosyasında `HB_ADMIN_USERNAME` için bir kullanıcı adı ve `HB_ADMIN_PASSWORD` için benzersiz, uzun bir şifre belirleyin. Şifrede özel karakter varsa değeri tek tırnak içine alın.
2. `docker compose up -d --build` komutunu çalıştırın. Durumu görmek için `docker compose ps` kullanın.
3. Aynı bilgisayarda [paneli açın](http://127.0.0.1:8080/login). İlk girişten sonra **Ayarlar** bölümünden şifrenizi değiştirin.
4. `.env` içindeki `HB_ADMIN_PASSWORD` değerini boşaltın. `docker compose up -d --force-recreate` ile konteyneri yenileyin. İlk kurulum sonrasında uygulama şifreyi SQLite içindeki doğrulama kaydıyla kontrol eder. Kullanıcı adı hâlâ `.env` dosyasından gelir.

## Kullanım

- **Siteler** bölümüne alan adını ve satır başına bir anahtar kelime girin.
- **Ayarlar** bölümünden ülke, dil, çalışma saatleri, eşzamanlı oturum sayısı ve sayfa sayısını seçin. Otomatik takip başlangıçta kapalıdır. İlk denemeyi tek oturumla yapın.
- **Oturumlar** bölümünden sonuçları ve ziyaret edilen sayfaları inceleyin. Doğrulama veya erişim sınırı çıkarsa kuyruk durur. Sonucu elle kontrol edip sıralamayı kaydedebilirsiniz.

Google Search Console veya API anahtarı gerekmez. Google bir doğrulama ekranı gösterebilir veya sonuç sayfasını değiştirebilir. Bu durumlarda otomatik sıra tespiti yapılamayabilir. Site içi kontrolde JavaScript kapalıdır ve formlar gönderilmez. Yalnızca kontrol izniniz olan sitelerde kullanın.

## Sunucu ayarları

Compose varsayılan olarak yalnızca `127.0.0.1:8080` adresinde dinler. Uzak sunucuya özel erişim için kendi bilgisayarınızda `ssh -N -L 8080:127.0.0.1:8080 kullanici@sunucu` ile tünel açabilirsiniz.

Bir alan adı üzerinden HTTPS erişimi için ters proxy’yi yerel porta yönlendirin. `.env` içinde `HB_PUBLIC_ORIGIN=https://panel.example.com` değerini kendi adresinizle değiştirin ve `HB_SECURE_COOKIES=1` yapın. Adrese `/login` eklemeyin. Proxy, tarayıcının gönderdiği Origin başlığını korumalıdır. `HB_TRUST_PROXY` seçeneğini yalnızca güvenilir proxy gelen X-Forwarded-For başlığını gerçek istemci adresiyle değiştiriyorsa açın. Değişiklikten sonra konteyneri yenileyin.

Varsayılan sınırlar **0,5 CPU ve 512 MB RAM**. Bunları `docker-compose.yml` içinden değiştirebilirsiniz. Veriler `./data` altında kalır. Sitenin verileri, oturumlar ve eklenen proxy bilgileri bu dizinde tutulur. Bu dizini, yedekleri ve `.env` dosyasını paylaşmayın.

## Düzenleme ve güncelleme

| Düzenlemek istediğiniz bölüm | Konum |
| --- | --- |
| Panel görünümü, stiller ve formlar | [app/templates](app/templates) |
| Giriş, oturum ve yapılandırma | [app/main.py](app/main.py), [app/security.py](app/security.py), [app/config.py](app/config.py) |
| Panel işlemleri | [app/routers](app/routers) |
| Zamanlama, arama ve sayfa kontrolü | [app/engine](app/engine) |
| Veritabanı şeması | [app/schema.sql](app/schema.sql) |

GitHub’a yapılan değişiklikler sunucuya otomatik kurulmaz. Bu depodan klonlanmış bir kurulumda güncellemeden önce servisi durdurun ve `.env` ile `data/` dizinini depo dışında özel bir konuma yedekleyin. Ardından proje dizininde çalıştırın.

```bash
git pull --ff-only
docker compose up -d --build --force-recreate
docker compose ps
```

## Çevrimdışı testler

İmaj oluşturulduktan sonra testler dış ağa bağlanmadan ve canlı veritabanına erişmeden çalışır. Her test geçici bir veritabanı kullanır.

```bash
docker build -t hitbot-test .
docker run --rm --init --network none --user 1000:1000 \
  --cpus 0.5 --memory 512m --shm-size 128m \
  -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$PWD/tests:/app/tests:ro" \
  -v /usr/share/zoneinfo/Europe/Istanbul:/usr/share/zoneinfo/Europe/Istanbul:ro \
  hitbot-test sh -ec 'for file in tests/*.py; do python - < "$file"; done'
```
