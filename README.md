# Проверка на удостоверенията

TextChecker проверява чакащите удостоверения на zanimalnik.com. Първо търси линкове, имейли и поредици от цифри, които приличат на телефон или ЕГН. За останалите записи използва локален, квантизиран модел на CPU. Присъдите са `approved`, `rejected` и `unsure`. Причините са кратки и от предварително определен списък. В обобщението и issue-то се показват само номера и присъди.

## Локално пускане

Нужни са Python 3.10+ и, за модела на Linux x86-64, `curl` и `tar`.

```sh
python3 -m unittest discover -s tests -v
```

В един терминал пусни mock сървъра със синтетични данни, а в друг пусни клиента:

```sh
MODERATION_TOKEN=mock PYTHONPATH=. python3 tests/mock_server.py
```

```sh
export MODERATION_TOKEN=mock
export MODERATION_BASE_URL=http://127.0.0.1:8765
python3 moderator.py --dry-run
python3 moderator.py
python3 moderator.py
```

Пробното пускане и първото нормално пускане отчитат удостоверение №1 като `rejected`. Следващото нормално пускане намира празна опашка. Вграденият пример съдържа линк и не изисква модел.

## Измерване и избор на модел

| Кандидат | Лиценз | Безобидни одобрени | Безобидни отхвърлени | За отхвърляне, но одобрени | Гранични за преглед | Време |
| --- | --- | --- | --- | --- | --- | --- |
| Qwen2.5 1.5B Instruct Q4_K_M (първи промпт) | Apache 2.0 | 0/26 | 0/26 | 0/26 | 11/12 | 100,2 s |
| Qwen2.5 1.5B Instruct Q4_K_M | Apache 2.0 | 8/26 | 12/26 | 0/26 | 7/12 | 82,4 s |
| Qwen3 1.7B Q4_K_M | Apache 2.0 | 5/26 | 1/26 | 0/26 | 5/12 | 104,3 s |

Източници за моделите: [Qwen2.5 GGUF](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF), [Qwen3 GGUF](https://huggingface.co/bartowski/Qwen_Qwen3-1.7B-GGUF).

Няма избран модел. И двата кандидата завършиха измерването с празен кеш под 15 минути. Всеки одобри 0 от 26 примера за отхвърляне, но и двата останаха под прага от 80% за безобидните. Таблицата отчита целия тестов набор и не измерва пускане срещу сайта. [Първи промпт](https://github.com/zlatkamolova/TextChecker/actions/runs/46960896938) · [Уточнен промпт](https://github.com/zlatkamolova/TextChecker/actions/runs/46961592058)

Пусни **Certificate moderation → Run workflow → benchmark** в GitHub Actions или изпълни на Linux x86-64:

```sh
python3 models.py qwen
python3 models.py qwen3
```

Сравни `harmful_approved`, `harmless_approved`, `harmless_rejected` и времената. Избери модел само при нула одобрени примера за отхвърляне, нула отхвърлени безобидни примера и поне 80% одобрени безобидни примера. Попълни таблицата след реалното измерване. Провери лимита от 15 минути на GitHub runner, включително с празен кеш. `total_seconds` включва изтеглянето, а `inference_seconds` измерва проверката на целия тестов набор.

Добавяй по един JSON обект на ред в `tests/cases.jsonl`, с полета `name`, `action` и очакван `verdict`. Ползвай измислени имена и данни. Измервай отново при промяна на промпта, теглата или модела.

## GitHub Actions

1. В **Settings → Secrets and variables → Actions → Secrets** добави `MODERATION_TOKEN`, издаден от сайта.
2. Пусни **Certificate moderation → Run workflow** с изключено `benchmark`. Препоръките са в бек офиса на zanimalnik под **Удостоверения → Препоръка на проверката**, а броят и номерата за преглед са в обобщението на изпълнението. За проба само в GitHub включи `dry_run`.
3. За пробата се използва измерената ревизия на Qwen3. При друг пробен модел задай заедно `MODERATION_MODEL`, `MODERATION_MODEL_REVISION` и `MODERATION_MODEL_SHA256` от измерването му.

Планираните и обикновените ръчни пускания обработват до 10 партиди по 50 непроверени записа и записват препоръките през `POST /api/moderation/verdicts`. API-то на zanimalnik пази препоръката, причината и времето на проверката. Само администраторът може да скрие или покаже удостоверение. При `dry_run` се проверяват първите до 50 записа и резултатите остават в GitHub. При празна опашка се прескачат кешът и моделът. Дневното пускане е в 03:17 UTC. GitHub може да забави изпълнението.

Използваме `ubuntu-24.04`. Според документацията стандартният Linux x64 runner има 4 vCPU, 16 GB RAM и 14 GB SSD за публично репо или 2 vCPU, 8 GB RAM и 14 GB SSD за частно репо. Кешът по подразбиране е 10 GB на репо, а записи без достъп над 7 дни се изчистват. Ключът включва модела, ревизията и SHA-256. Проверяваме SHA-256 и при възстановяване от кеша. Изпълнимият файл е от фиксирано издание на llama.cpp `b8123` и също се проверява по SHA-256. [Runner-и](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) · [Кеш](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching)

GitHub изключва графика в публично репо след 60 дни без активност. При очаквана ниска активност сложи напомняне да проверяваш датата на последното планирано пускане и при нужда включи workflow-а отново в **Actions**. [Правила за графика](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)
