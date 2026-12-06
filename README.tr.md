# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [**Türkçe**](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Web sitesi:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/tr/index.html) — Claude Code için tüm Vobank eklentileri tek yerde

**Windows'ta Claude Code için eller ve gözler.** Claude'a ekran görüntüsü, fare, klavye ve pencere kontrolü veren bir MCP sunucusu (Claude Code eklentisi `arms`). Varsayılan olarak Claude, **paralel bir dünyada**, yani ayrı ve tek kullanımlık bir Windows masaüstünde çalışır; böylece kendi farenizi ve klavyenizi kullanmaya devam edersiniz. Saf Python 3.9+ standart kütüphanesi, bağımlılık yok.

> **Tehdit modeli kısaca.** Ana makine (host) denetimi - Claude'un gerçek masaüstünüzde çalışması - varsayılan olarak kapalıdır. İzin verdiğinizde Claude orada fare ve klavyenizle yapabileceğiniz şeyleri yapabilir. Host korumaları (kabuklar yasak, betik dosya adı yok, başlatıcı / görev çubuğu kuralları, kapatma yasak listesi, acil durdurma) **kazara zararı ve modelin bariz hatalarını** engeller - bir kabuğa yazmak, bir betik kaydedip çalıştırmak, güç tuşları ve yazılan güç komutları -, modeli çok sayıda sıradan arayüz adımıyla yönlendiren kararlı bir saldırganı değil. Güvenilmeyen görevler veya içerik için paralel dünyayı (Windows Sandbox / bir VM) kullanın: gerçek yalıtım sınırı odur. Ayrıntılar ve korumaların göremediklerinin dürüst listesi: [SECURITY.md](SECURITY.md).

## Neden paralel dünya

Çoğu masaüstü kontrol aracı gerçek masaüstünüzü sürer: model tıklarken fareye dokunamazsınız ve yanlış bir tık gerçek dosyalarınıza ve hesaplarınıza denk gelir. claude-arms eylemleri Windows Sandbox'a (kapatılınca atılan yepyeni bir masaüstü) veya bir VM'ye gönderir. Siz çalışmaya devam edersiniz; Claude kendi ekranını kullanır. Gerçek masaüstü («host») yalnızca siz açıkça etkinleştirirseniz kullanılabilir.

## Kurulum

Eklenti olarak:

```
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install arms@vobank
```

Bir klondan:

```
git clone https://github.com/Vobank/claude-arms
claude mcp add arms -- <path>/claude-arms/launcher/claude-arms
```

Python 3.9+ gerekir. Windows'ta başlatıcı önce `py -3`'ü, sonra `python`'u dener; diğer sistemlerde `launcher/claude-arms` önce `python3`'ü, sonra `python`'u dener. pip ile kurulacak bir şey yok.

## Paralel dünya kurulumu

### Windows Sandbox (önerilir)

Windows 10/11 **Pro, Enterprise veya Education** (Home olmaz) ve BIOS/UEFI'de etkin CPU sanallaştırması gerekir. Yönetici olarak tek seferlik kurulum:
1. PowerShell'i yönetici olarak açın.
2. Çalıştırın: `Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All`
3. Yeniden başlatın.

Ardından Claude'dan bilgisayarı kullanmasını isteyin; `world_start` çağrılır (30-90 sn). Host'taki Python normal bir kurulum olmalıdır (python.org yükleyicisi), Microsoft Store sürümü olmamalıdır: sandbox Python klasörünüzü salt okunur olarak eşler.

### Bunun yerine bir VM veya başka bir PC

Konuk ajanı Windows VM'nin (Hyper-V, VirtualBox, başka bir makine) içinde çalıştırın ve host'u ona yönlendirin:

```
python -m claude_arms.guest --bind auto --token-file %LOCALAPPDATA%\claude-arms\guest-token.txt
```

(`claude_arms` klasörünü oraya kopyalayın; tek ihtiyacı standart kütüphanedir). Token dosyasını `%LOCALAPPDATA%` altında tutun (orada yalnızca hesabınız okuyabilir; Linux/macOS'ta 0600 kipiyle oluşturulur), asla `C:\` gibi paylaşılan bir klasörde değil. Dosyada zaten bir token varsa ajan onu yeniden kullanır; yenisi için dosyayı silin. Ajan, özel olmayan bir adreste dinleyecekse yüksek sesle uyarı verir. Ardından Claude Code'u başlatan ortamda:

```
set ARMS_WORLD_URL=http://<vm-ip>:47801
set ARMS_WORLD_TOKEN_FILE=<absolute path to a copy of the token file>
```

Token, harf, rakam ve `- . _ ~ + /` karakterlerinden oluşan 32-512 karakterdir. `ARMS_WORLD_TOKEN_FILE` yerel bir sürücüde mutlak bir yol olmalı ve yalnızca token'ı içermelidir; başka her şey hatayla reddedilir ve asla gönderilmez. `ARMS_WORLD_URL`, özel bir ağdaki diğer makinenin IP adresi olmalıdır (`10.x`, `172.16-31.x`, `192.168.x` veya IPv6 `fc00::/7`). Ana bilgisayar adları, geri döngü (`127.x`, `::1`, `localhost`), bu PC'nin kendi adresleri ve link-local adresler (`169.254.x`, `fe80::`) reddedilir; çünkü bu PC'deki bir «dünya», onay penceresi olmadan gerçek masaüstünüz olurdu. Genel (public) bir adres de, token oraya gönderileceği için reddedilir; ancak ayrıca `ARMS_WORLD_ALLOW_PUBLIC=1` ayarlarsanız olur (tehlikeli: token ve her ekran görüntüsü, denetlemediğiniz ağlardan geçer).

### Gerçek masaüstü (isteğe bağlı)

Claude Code'u başlatan ortamda `ARMS_ALLOW_HOST=1` ve `ARMS_TARGET=host` değişkenlerinin **ikisini birden** ayarlayın, sonra onu başlatın (veya yeniden başlatın). Model çalışma sırasında gerçek masaüstünüze geçemez: `set_target host` yalnızca bu şekilde başlatılmış bir sunucuda çalışır; başka bir sunucuda, kullanıcının bu ayarlarla yeniden başlatması gerektiğini söyler.

Bu değişkenler host denetimini yalnızca *mümkün* kılar; klonlanmış bir projenin `.claude/settings.json` dosyası da bunları ayarlayabilir. Claude host'u gerçekten ilk kullandığında, bir Windows penceresi (her zaman en üstte) Claude'un gerçek fare ve klavyenizi denetleyip denetleyemeyeceğini sorar; proje klasörünü, gerçek ayarlarınızla nasıl durduracağınızı ve korumaları zayıflatan her ayarı listeleyen bir UYARI bloğunu gösterir (`ARMS_ALLOW_HOST_SHELL=1`, `ARMS_FAILSAFE_CORNER=0`, varsayılan olmayan bir `ARMS_FAILSAFE_HOTKEY`, `ARMS_YIELD_TO_HUMAN=0`, `ARMS_ALLOW_SECRETS=1`, yükseltilmiş bir hız sınırı, 30'un üzerinde `ARMS_CONSENT_IDLE_MINUTES`, ekran görüntülerinin gittiği klasörle birlikte `ARMS_AUDIT_SCREENSHOTS=1`, `ARMS_AUTO_SCREENSHOT=0`). Yalnızca **Allow** üzerine bir fare tıklaması bunu etkinleştirir; bu, MCP sunucusu duruncaya, ekranı kilitleyene veya kullanıcı değiştirene, bir UAC istemi güvenli masaüstüne geçene ya da Claude masaüstünüzü 30 dakika kullanmayana kadar sürer (`ARMS_CONSENT_IDLE_MINUTES`); sonrasında bir sonraki host çağrısında yeniden sorulur (ekran kilitliyken asla). Allow'un klavye kısayolu yoktur, klavye ona hiç basamaz ve pencere etkin olduktan yaklaşık 1,5 sn sonra tıklanabilir hâle gelir; böylece yazmakta olduğunuz bir tuş veya başıboş bir tıklama onu yanıtlayamaz. **Deny**, Esc, pencereyi kapatmak veya 2 dakika içinde yanıt vermemek Claude'u oturumun geri kalanında paralel dünyada tutar; etkileşimli masaüstü olmayan bir oturum (kilitli ekran, hizmet) da öyle. Hiçbir ayar pencereyi atlamaz ve claude-arms içindeki hiçbir şey onu yanıtlamaz. Yalnızca Windows'un gerçek bir fareden geldiğini bildirdiği tıklama sayılır: yazılımla enjekte edilen tıklamalar (`SendInput`, pencere iletileri, UI Automation) yok sayılır. Dürüst sınır: yönetici haklarına sahip bir program (ör. sanal bir giriş sürücüsü) yine de bir donanım tıklamasını taklit edebilir ve kabuk aracı olan bir modelin masaüstünüze başka yolları vardır (bkz. SECURITY.md).

## Araçlar

| Araç | Ne yapar |
|---|---|
| `screenshot` | Hedef ekranın PNG'si (uzun kenar <= `ARMS_MAX_SIDE`); isteğe bağlı `monitor` ve yakınlaştırma `region` |
| `click` | x,y noktasına tıkla (düğme, çift tık, değiştirici tuşlar) |
| `move` | Fareyi taşı (hover) |
| `drag` | Bas, sürükle, bırak |
| `scroll` | Fare tekerleği yukarı/aşağı/sola/sağa |
| `type_text` | Metin yaz (her dilde); gizli bilgiye benzeyen metni reddeder |
| `press_keys` | Tuş veya kombinasyon, ör. `ctrl+s`, ya da bir dizi |
| `list_windows` | Başlık, süreç, durum, rect ile üst düzey pencereler |
| `focus_window` | Bir pencereyi başlığa/sürece göre öne getir, doğrulanır |
| `list_elements`, `click_element` | Bir pencerenin arayüz öğelerini (Windows UI Automation: ad, tür, dikdörtgen) listeler ve ad/tür/automation id ile birine tıklar; `click` ile aynı denetimlerden geçer |
| `wait` | Arayüzü bekle, sonra ekran görüntüsü al |
| `world_status` | Dünyanın ve etkin hedefin durumu |
| `world_start` | Paralel dünyayı başlat ve hedef yap |
| `world_stop` | Dünyayı kapat (bir sandbox atılır) |
| `set_target` | `world` veya `host` (host yalnızca `ARMS_ALLOW_HOST=1` ve `ARMS_TARGET=host` ile başlatılmış bir sunucuda, penceredeki Allow tıklamanızdan sonra) |

Eylemler varsayılan olarak yeni bir ekran görüntüsü döndürür (`ARMS_AUTO_SCREENSHOT`). Koordinatlar son ekran görüntüsüne göredir.

## Yapılandırma

Ortam değişkenleri, MCP sunucusu başlarken okunur. Aralık dışındaki sayılar sınıra çekilir.

| Değişken | Varsayılan | Anlamı |
|---|---|---|
| `ARMS_ALLOW_HOST` | `0` | Gerçek masaüstüne izin ver (ayrıca `ARMS_TARGET=host` ve penceredeki Allow'unuz gerekir) |
| `ARMS_TARGET` | `world` | Başlangıç hedefi; `ARMS_ALLOW_HOST=1` ile birlikte `host`, gerçek masaüstünü etkinleştirir |
| `ARMS_MAX_SIDE` | `1280` | Ekran görüntüsünün uzun kenarı, px (256-4096) |
| `ARMS_AUTO_SCREENSHOT` | `1` | Her eyleme bir ekran görüntüsü ekle |
| `ARMS_SETTLE_MS` | `400` | Bir eylemden sonra ekran görüntüsünden önce bekleme, ms (0-10000) |
| `ARMS_DRAW_CURSOR` | `1` | İmleci ekran görüntülerine çiz |
| `ARMS_RATE_LIMIT` | `120` | Dakikadaki eylem sayısı (1-6000) |
| `ARMS_RATE_BURST` | `20` | Ani yük (burst) boyutu (1-1000) |
| `ARMS_FAILSAFE_CORNER` | `1` | Herhangi bir ekranın herhangi bir köşesi host kontrolünü durdurur |
| `ARMS_FAILSAFE_HOTKEY` | `ctrl+alt+f12` | Host kontrolünü durduran kısayol (kapatılamaz: boş veya geçersiz değer, uyarıyla `ctrl+alt+f12`'ye döner) |
| `ARMS_YIELD_TO_HUMAN` | `1` | Bir insan PC'yi kullanırken host eylemlerini durdur/reddet |
| `ARMS_ALLOW_SECRETS` | `0` | `type_text`'in gizli bilgiye benzeyen metin yazmasına izin ver |
| `ARMS_ALLOW_HOST_SHELL` | `0` | **Tehlikeli.** Gerçek masaüstünde komut kabuklarına, terminallere ve başlatıcılara, adres çubuklarına ve betik dosya adlarına klavye girişine ve tıklamaya izin verir (yolda yalnızca yasak listesi kalır); onay penceresinde listelenir |
| `ARMS_CONSENT_IDLE_MINUTES` | `30` | Host izni, host kullanılmadan bu kadar dakika geçince sona erer (1-1440); bir sonraki kullanımda yeniden sorulur |
| `ARMS_STATE_DIR` | `%LOCALAPPDATA%\claude-arms` | Durum klasörü (dünya dosyaları, denetim günlüğü); mutlak yerel yol, Başlangıç/otomatik çalıştırma klasöründe olmamalı |
| `ARMS_AUDIT_LOG` | `<state dir>\audit.jsonl` | Denetim günlüğü yolu; `.jsonl` ile biten mutlak yerel yol, Başlangıç/otomatik çalıştırma klasöründe olmamalı |
| `ARMS_AUDIT_SCREENSHOTS` | `0` | Ekran görüntülerini de günlüğün yanına kaydet |
| `ARMS_WORLD_URL` | - | Konuk ajan URL'si (VM kipi): yalnızca özel ağ IP'si; ana bilgisayar adları, geri döngü, link-local, genel ve bu PC'nin kendi adresleri reddedilir |
| `ARMS_WORLD_ALLOW_PUBLIC` | `0` | **Tehlikeli.** `ARMS_WORLD_URL` için genel (özel olmayan) adrese izin ver; token oraya gönderilir |
| `ARMS_WORLD_TOKEN` / `ARMS_WORLD_TOKEN_FILE` | - | Konuk ajan token'ı veya yalnızca onu içeren bir dosyanın mutlak yolu |
| `ARMS_WORLD_START_TIMEOUT` | `180` | Dünyayı beklenecek saniye (10-1800) |
| `ARMS_SANDBOX_MEMORY_MB` | `4096` | Sandbox belleği, MB (1024-65536) |
| `ARMS_SANDBOX_VGPU` | `0` | Sandbox'ta vGPU'yu etkinleştir |
| `ARMS_GUEST_PORT` | `47801` | Konuk ajan portu (1024-65535) |
| `ARMS_GUEST_BIND` | `auto` | Konuk ajanın bağlandığı arayüz IP'si |

## Güvenlik

- **Dünya ve host.** Varsayılan paralel dünyadır. Gerçek masaüstü, sunucu başlamadan önce sizin ayarladığınız `ARMS_ALLOW_HOST=1` ve `ARMS_TARGET=host` **ve** ilk kullanımda yerel bir onay penceresinde Allow üzerine fare tıklamanızı gerektirir. Model ona geçemez. Dürüst sınır: ayrıca bir kabuğa (Claude Code'un Bash aracı) sahip bir model masaüstünüze başka yollarla ulaşabilir; pencere, arms yolunu kazara veya enjekte edilmiş yetki yükseltmesinden ve bir depoyla gelen ayarlardan korur.
- **Onay penceresi.** Her zaman en üstte; proje klasörünü, gerçek ayarlarla nasıl durdurulacağını ve korumaları zayıflatan her ayar için bir UYARI bloğunu gösterir. Host denetimini yalnızca Allow üzerine bir fare tıklaması etkinleştirir; MCP sunucusu durunca, ekran kilitlenince veya kullanıcı değişince, güvenli masaüstüne (UAC) geçilince ya da boşta kalınca (30 dakika, `ARMS_CONSENT_IDLE_MINUTES`) sona erer; bir sonraki host çağrısında yeniden sorulur. Klavye kısayolu yoktur, klavye ona basamaz ve pencere etkin olduktan yaklaşık 1,5 sn sonra tıklanabilir hâle gelir. Deny, Esc, pencereyi kapatmak, 2 dakika yanıtsızlık veya etkileşimli masaüstü olmayan bir oturum Claude'u oturumun geri kalanında paralel dünyada tutar. Hiçbir ayar pencereyi atlamaz ve claude-arms içindeki hiçbir şey onu yanıtlamaz.
- **Acil durdurma (fail-safe).** Farenin herhangi bir ekranın herhangi bir köşesinde olması veya `ctrl+alt+f12`, MCP sunucusu yeniden başlayana kadar host kontrolünü durdurur. Girdi grupları arasında da denetlenir, bu yüzden uzun bir `type_text` ortada durur; tetiklendiği sürece her host çağrısı (ekran görüntüleri de, bir eylemden sonrakiler dahil) reddedilir.
- **İnsana yol ver.** Sizin kendi girdiniz bir sonraki host eylemini reddettirir ve çalışan birini durdurur (örnekleme ile; bkz. SECURITY.md). Dünyaya geçip geri dönmek, bu arada yaptığınız girdiyi unutturmaz ve Claude harekete geçmeden önce yeni bir host ekran görüntüsü almalıdır.
- **Host kabukları yasaktır (birincil host kuralı).** Gerçek masaüstünde komut kabuklarına, terminallere veya başlatıcılara (cmd, PowerShell, Windows Terminal, bash/WSL, Çalıştır penceresi, Görev Yöneticisi, Başlat/arama, PowerToys Run ve benzerleri) ve adres çubuklarına (Dosya Gezgini, Aç / Farklı Kaydet pencereleri) klavye girişi ve tıklama gitmez; fare de dahil: bu pencerelerdeki tıklamalar ve sürüklemeler reddedilir. Bir Kaydet penceresine, yeniden adlandırma kutusuna veya Gezgin'in dosya listesine betik ya da çalıştırılabilir uzantılı dosya adı yazılamaz (`.bat .cmd .ps1 .vbs .js .lnk .exe .py` ve diğerleri): yazıp sonra başlatmak engellenir. `win+r` reddedilir; Başlat'ı açan veya pencere değiştiren tuşlar (`win...`, `alt+tab`) bir çağrının son tuşu olmalıdır ve bir sonraki klavye çağrısından önce yeni bir ekran görüntüsü gerekir; görev çubuğuna veya masaüstüne tıklandıktan sonra da öyle; görev çubuğunda sağ / orta tıklama yok. Programı belirlenemeyen bir pencere kabuk sayılır. Bu, bilinen programların bir listesidir. Kabuk işleri paralel dünyada yapılmalıdır; bu kuralı yalnızca siz `ARMS_ALLOW_HOST_SHELL=1` ile kaldırabilirsiniz (tehlikeli; onay penceresinde gösterilir).
- **Host yasak listesi.** Gerçek masaüstünde `win+l`, `win+x`, `ctrl+alt+delete`, masaüstünde/görev çubuğunda `alt+f4` (gönderimden hemen önce yeniden denetlenir) ve yazılan kapatma/yeniden başlatma/oturum kapatma/kilitleme komutları reddedilir; tuş tuş hecelenmiş (shift, sayısal tuş takımı, geri silme), Unicode tire/tırnaklarla yazılmış veya birkaç çağrıya bölünmüş olsalar da. Bu bir sezgiseldir: kararlı bir gizleme bunu aşar.
- **Gizli bilgi sezgiseli.** Parola, anahtar, PIN veya tek kullanımlık koda benzeyen metin yazılmaz; `press_keys` ile heceleniyorsa da (sezgisel, garanti değil). `ARMS_ALLOW_SECRETS=1` bunu kapatır.
- **Denetim ve hız sınırı.** Her eylemin denetim günlüğü; host'ta yazılan metin ve basılan tuşlar yalnızca uzunluk ve anahtarlı bir parmak izi olarak saklanır. Eylem hız sınırı (token bucket).
- **Konuk ajan.** Token kimlik doğrulaması, adres başına geri çekilme, tek arayüze bağlanma, DNS rebinding ve tarayıcı kaynağı denetimleri. Paralel dünyadan gelen metin uzunluk sınırına tabidir, denetim karakterlerinden arındırılır ve güvenilmez olarak etiketlenir.
- **Korumaların göremedikleri** (tam liste SECURITY.md'de): bir Gezgin bağlam menüsü («Birlikte aç», «PowerShell ile çalıştır»), diskte zaten bulunan bir betiğe çift tıklama, Gezgin'de bir dosyayı yorumlayıcının üzerine sürüklemek, kendi çalıştırma özellikleri olan uygulamalar (bir düzenleyicinin Run/Tasks'ı, makrolar), başka uygulamalara gömülü terminaller, listede olmayan başlatıcılar. Bir uygulamanın kendi yeniden başlat/kapat düğmesine (Windows Update'in "Şimdi yeniden başlat" düğmesi, yükleyiciler, üretici tepsi menüleri) tıklamak engellenmez ve host'u yeniden başlatabilir. Güvenilmeyen işin paralel dünyada yapılması bu yüzdendir.
- **Sınırlar.** Host ve sandbox yalnızca Windows'ta. Windows Home'da Windows Sandbox yoktur; VM kullanın. Sezgiseller (gizli bilgi, insan etkinliği) riski azaltır ama ortadan kaldırmaz. Gerçek sandbox çalıştırması henüz yapılmadı.

Ayrıntılar ve tehdit modeli: [SECURITY.md](SECURITY.md). Denetim günlüğü: `%LOCALAPPDATA%\claude-arms\audit.jsonl` (JSON lines) veya `ARMS_AUDIT_LOG`.

Tam belgeler: [README.md](README.md) (İngilizce)
