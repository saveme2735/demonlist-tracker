# Demonlist Tracker

## English

1. Sign in to GitHub with access to this private repository and [download the Windows x64 ZIP](https://github.com/saveme2735/demonlist-tracker/blob/cpp-downloader/portable/DemonlistTracker-Windows-x64.zip).
2. Extract the entire archive and open `console.cmd`. Windows 10 (1903+) and Windows 11 x64. No installation required.
3. Run `update` to download the database, or copy the `data` folder from the [archive with a ready-to-use database](https://github.com/saveme2735/demonlist-tracker/releases/tag/windows-partial-v1) next to `console.cmd`. You can search offline once the database is in place.

| Command | What it does |
| --- | --- |
| `Acu`, `#53`, `id 93091893` | Find a level by name, Global rank, or GD ID |
| `player Zoink`, `@123` | Find a player by name or open a profile by internal ID |
| `top`, `top country US` | Show the worldwide or country leaderboard by completion points |
| `victors`, `progress` | On a level card, list completions or partial records |
| `country US`, `countries` | Filter a level’s victors by country or show country totals |
| `list`, `completed`, `progress` | On a player card, show all results, completions, or partial records |
| `hardest`, `hardest country US` | Compare hardest levels worldwide or by country. On a profile, `hardest country` uses the player’s country |
| `1`, `profile 1`, `data 1` | Use the row number to see confirmations and videos, open a player from a level list, or show source JSON |
| `next`, `prev`, `back`, `exit` | Turn pages, return to search, or quit |
| `update`, `update partial` | Refresh all three lists or download new records using the cache. The first update may take a while |

Profiles show total completion points and worldwide and country ranks. Each currently ranked Global level scores once per player for a verified 100% completion or verification from any of the three lists. Ties share a rank.

## Русский

1. Войдите в GitHub с аккаунта, у которого есть доступ к приватному репозиторию, и [скачайте ZIP для Windows x64](https://github.com/saveme2735/demonlist-tracker/blob/cpp-downloader/portable/DemonlistTracker-Windows-x64.zip).
2. Распакуйте весь архив и откройте `console.cmd`. Поддерживаются Windows 10 (1903+) и Windows 11 x64. Установка не нужна.
3. Введите `update`, чтобы скачать базу, или скопируйте папку `data` из [архива с готовой базой](https://github.com/saveme2735/demonlist-tracker/releases/tag/windows-partial-v1) рядом с `console.cmd`. Когда база на месте, поиск работает без интернета.

| Команда | Что делает |
| --- | --- |
| `Acu`, `#53`, `id 93091893` | Ищет уровень по названию, позиции Global или GD ID |
| `player Zoink`, `@123` | Ищет игрока по нику или открывает профиль по внутреннему ID |
| `top`, `top country US` | Показывает мировой рейтинг или рейтинг страны по очкам за прохождения |
| `victors`, `progress` | В карточке уровня показывает прохождения или частичные результаты |
| `country US`, `countries` | Фильтрует прошедших уровень по стране или показывает статистику по странам |
| `list`, `completed`, `progress` | В профиле показывает все результаты, прохождения или частичный прогресс |
| `hardest`, `hardest country US` | Сравнивает хардесты по всему миру или по стране. В профиле `hardest country` берёт страну игрока |
| `1`, `profile 1`, `data 1` | По номеру строки показывает подтверждения и видео, открывает игрока из списка уровня или выводит исходный JSON |
| `next`, `prev`, `back`, `exit` | Листает страницы, возвращает к поиску или закрывает программу |
| `update`, `update partial` | Обновляет все три списка или докачивает новые записи с учётом кэша. Первое обновление может занять время |

Профиль показывает сумму очков за прохождения и место по миру и по стране. Каждый уровень из текущего рейтинга Global приносит очки один раз за подтверждённые 100% или верификацию на любом из трёх сайтов. При равенстве очков игроки делят место.
