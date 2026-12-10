# spot-mixes-2

Два плейлиста в Spotify, которые сами обновляются каждую ночь через GitHub Actions:

| Плейлист | Откуда артисты | Workflow | Время (Варшава, зима) |
| --- | --- | --- | --- |
| **Mix · Liked Songs** | все артисты из «Любимых треков» | `liked.yml` | ~04:17 |
| **Mix · Following** | артисты, на которых вы подписаны | `following.yml` | ~04:47 |

От каждого артиста берутся 3 случайных трека, всего до 200. Плейлисты публичные: их можно открыть в семейной группе и в Android Auto.

Основано на [bodiug/spotify-dna](https://github.com/bodiug/spotify-dna) (MIT), добавлен режим `--artist-source`.

---

## Настройка (один раз)

### 1. Приложение в Spotify

1. Откройте <https://developer.spotify.com/dashboard> и нажмите **Create app**.
2. Redirect URI: `http://127.0.0.1:8888/callback`. API: **Web API**.
3. В **Settings** скопируйте **Client ID** и **Client Secret**.

### 2. Вход на компьютере (нужен [uv](https://docs.astral.sh/uv/))

Склонируйте или скачайте этот репозиторий, затем в его папке выполните:

**Windows (PowerShell)**
```powershell
$env:SPOTIPY_CLIENT_ID="..."
$env:SPOTIPY_CLIENT_SECRET="..."
uv run login.py
```

**Mac / Linux**
```bash
export SPOTIPY_CLIENT_ID="..."
export SPOTIPY_CLIENT_SECRET="..."
uv run login.py
```

Откроется браузер, разрешите доступ. Скрипт выведет текст между линиями, скопируйте его.

**Если Windows блокирует uv/Python (Smart App Control)**: скачайте `login.ps1` и выполните в PowerShell

```powershell
powershell -ExecutionPolicy Bypass -File login.ps1
```

Он спросит Client ID и Secret, откроет вход в Spotify, попросит вставить адрес из браузера (страница не откроется — так и должно быть) и скопирует токен в буфер обмена.

### 3. Секреты на GitHub

**Settings → Secrets and variables → Actions → New repository secret**:

| Имя | Значение |
| --- | --- |
| `SPOTIPY_CLIENT_ID` | Client ID |
| `SPOTIPY_CLIENT_SECRET` | Client Secret |
| `SPOTIFY_TOKEN_CACHE` | текст из шага 2 |

### 4. Первый запуск

**Actions → Mix: Liked Songs → Run workflow**, затем то же для **Mix: Following**.
Плейлисты появятся у вас в «Медиатеке».

---

## Семейная группа

1. В Spotify откройте плейлист → **⋯ → Поделиться → Скопировать ссылку**.
2. Отправьте ссылку членам семьи. Им достаточно нажать **«Добавить в медиатеку»**.
3. Делается один раз: плейлист остаётся тем же, меняется только его содержимое, поэтому обновления видны всем автоматически.

Членам семьи **не нужно** ничего настраивать или входить в приложение разработчика.

## Настройки

Параметры задаются в `liked.yml` / `following.yml`, в блоке `with:`:

```yaml
with:
  artist_source: liked        # followed | liked | both
  playlist_name: "Mix · Liked Songs"
  tracks_per_artist: 3
  max_tracks: 200
  market: PL
```

Время запуска задаётся строкой `cron` (в UTC).

## Если что-то сломалось

- **Ошибка входа / `invalid_grant`**: снова выполните `uv run login.py` и обновите секрет `SPOTIFY_TOKEN_CACHE`.
- **`QUOTA_EXCEEDED` / 429**: сработали лимиты Spotify. Подождите сутки или уменьшите `max_tracks`.
- **Workflow перестал запускаться**: GitHub отключает расписание после 60 дней без изменений в репозитории. Включите его обратно во вкладке Actions.
