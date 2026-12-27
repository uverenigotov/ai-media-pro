"""Scheduled, no-paid-API editorial publishing for ArmavirteleRemont news."""
from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import html as html_lib
from datetime import date, datetime, timedelta, timezone
from email.utils import format_datetime
from html import escape
from typing import Any, Mapping
from zoneinfo import ZoneInfo


SITE_URL = "https://armavirteleremont.github.io/remontledtv/"
NEWS_URL = SITE_URL + "news/"
REPOSITORY = "armavirteleremont/remontledtv"
BRANCH = "main"
MOSCOW = ZoneInfo("Europe/Moscow")
MIN_INTERVAL_DAYS = 14
MAX_INTERVAL_DAYS = 14
DEFAULT_INTERVAL_DAYS = 14

# Carefully reviewed evergreen topics. No customer stories, prices, guarantees,
# model-specific instructions, or claims about a guaranteed service life.
ARTICLE_LIBRARY: tuple[dict[str, Any], ...] = (
    {
        "slug": "kak-uberech-televizor-ot-peregreva",
        "title": "Как уберечь телевизор от перегрева и лишней нагрузки",
        "description": "Практические советы по размещению телевизора, вентиляции корпуса и ранним признакам перегрева.",
        "keyword": "перегрев телевизора",
        "excerpt": "Как правильно разместить телевизор, не перекрывать вентиляцию и заметить признаки перегрева.",
        "lead": "Телевизор постоянно отводит тепло во время работы. Если корпусу не хватает пространства для вентиляции, температура внутри может повышаться, а электронные компоненты будут работать в менее благоприятных условиях.",
        "sections": [
            ("Оставьте свободное пространство вокруг корпуса", [
                "Не прижимайте телевизор вплотную к стене и не устанавливайте его в закрытую нишу без предусмотренной вентиляции. Точные зазоры смотрите в инструкции именно к вашей модели.",
                "Не кладите на корпус книги, ткань и другие предметы. Не закрывайте вентиляционные отверстия даже на короткое время."
            ]),
            ("Выберите место подальше от источников тепла", [
                "Не размещайте экран под прямыми солнечными лучами, рядом с радиатором отопления или над горячими приборами. Старайтесь избегать тесных мест, где скапливается тёплый воздух."
            ]),
            ("Удаляйте пыль без разборки", [
                "Отключите телевизор от сети и дайте ему остыть. Протрите доступные внешние поверхности мягкой сухой салфеткой. Не проталкивайте предметы внутрь вентиляционных отверстий и не вскрывайте корпус самостоятельно."
            ]),
            ("Обращайте внимание на изменения в работе", [
                "Повторяющиеся самопроизвольные выключения, нестабильная работа, необычный запах или сильный нагрев корпуса — повод прекратить использование и обратиться за диагностикой. Не пытайтесь проверять внутренние узлы самостоятельно."
            ]),
            ("Не пытайтесь решить всё снижением яркости", [
                "Настройки изображения влияют на энергопотребление и нагрев по-разному в зависимости от типа экрана и модели. Используйте подходящий режим изображения и рекомендации производителя, а не универсальные значения из интернета."
            ]),
        ],
        "note": "Нормальная температура и допустимые зазоры зависят от конструкции телевизора. Приоритет всегда у руководства производителя. Эти советы не заменяют диагностику неисправности."
    },
    {
        "slug": "zashchita-televizora-ot-skachkov-napryazheniya",
        "title": "Как защитить телевизор от перепадов напряжения",
        "description": "Что важно знать о питании телевизора, сетевых фильтрах, грозе и безопасном отключении техники.",
        "keyword": "защита телевизора от скачков напряжения",
        "excerpt": "Разбираем бытовые меры предосторожности при нестабильном электропитании и грозе.",
        "lead": "Телевизор подключён к электросети и чувствителен к качеству питания. Полностью исключить риск электрических повреждений бытовыми средствами нельзя, но аккуратная эксплуатация помогает снизить некоторые риски.",
        "sections": [
            ("Не перегружайте розетку и удлинитель", [
                "Не подключайте к одному дешёвому удлинителю сразу несколько мощных приборов. Проверяйте целостность кабеля, вилки и розетки. Нагрев, искрение, треск или запах гари требуют прекращения использования и проверки электриком."
            ]),
            ("Подбирайте защиту по характеристикам", [
                "Сетевой фильтр, ограничитель перенапряжения или источник бесперебойного питания решают разные задачи. Выбирайте устройство по параметрам сети, нагрузке и рекомендациям производителя телевизора. Надпись «защита» сама по себе не гарантирует нужный уровень безопасности."
            ]),
            ("Что делать во время грозы", [
                "Если гроза приближается и это можно сделать безопасно заранее, отключите чувствительную технику от сети. Не касайтесь вилок и кабелей мокрыми руками и не пытайтесь отключать оборудование во время непосредственной опасности."
            ]),
            ("Не выдёргивайте питание во время обновления", [
                "Если телевизор устанавливает обновление программного обеспечения, не отключайте его от сети без необходимости. Прерывание обновления может привести к сбою. Дождитесь завершения процесса, если нет признаков электрической опасности."
            ]),
            ("После сильного скачка следите за симптомами", [
                "Если после проблем с электросетью телевизор не включается, перезагружается, теряет изображение или издаёт необычные звуки, не разбирайте его. Отключите устройство при подозрении на повреждение и обратитесь к специалисту."
            ]),
        ],
        "note": "При запахе гари, искрении или нагреве розетки не продолжайте эксплуатацию. Сначала обеспечьте электробезопасность и обратитесь к квалифицированному электрику."
    },
    {
        "slug": "kak-pravilno-chistit-ekran-televizora",
        "title": "Как правильно чистить экран телевизора и не повредить покрытие",
        "description": "Безопасный уход за экраном телевизора: микрофибра, отключение питания и средства, которых лучше избегать.",
        "keyword": "как чистить экран телевизора",
        "excerpt": "Пошаговые правила ухода за экраном, корпусом и пультом без лишнего давления и агрессивной химии.",
        "lead": "Современные экраны имеют тонкие покрытия, которые можно повредить грубой тканью, сильным нажимом или неподходящей жидкостью. Для обычной пыли чаще всего достаточно аккуратного сухого ухода.",
        "sections": [
            ("Сначала выключите телевизор", [
                "Отключите устройство от питания и дождитесь, пока экран остынет. На тёмной поверхности обычно лучше заметны пыль и следы."
            ]),
            ("Используйте мягкую салфетку", [
                "Подойдёт чистая салфетка из микрофибры без песчинок и жёстких швов. Удаляйте пыль лёгкими движениями, не надавливая на матрицу."
            ]),
            ("Не распыляйте жидкость на экран", [
                "Если сухой салфетки недостаточно, используйте только способ и средство, разрешённые производителем вашей модели. Не наносите жидкость прямо на экран: она может попасть под рамку и внутрь корпуса."
            ]),
            ("Избегайте бытовой химии", [
                "Не применяйте спирт, растворители, средства для окон, абразивные порошки и бумажные полотенца, если инструкция производителя прямо не допускает их использование. Они могут оставить царапины или повредить покрытие."
            ]),
            ("Не забывайте о пульте и вентиляции", [
                "Корпус и пульт можно протирать слегка сухой мягкой салфеткой. Не заливайте жидкость в кнопки и разъёмы. Внешнюю пыль около вентиляционных отверстий убирайте без проталкивания грязи внутрь."
            ]),
        ],
        "note": "У разных производителей отличаются покрытия экранов и разрешённые способы ухода. Перед использованием любых чистящих средств проверьте руководство к конкретной модели."
    },
    {
        "slug": "pochemu-televizor-vklyuchaetsya-no-net-izobrazheniya",
        "title": "Телевизор включается, звук есть, а изображения нет: что проверить",
        "description": "Возможные причины отсутствия изображения при работающем звуке и безопасные действия до обращения в мастерскую.",
        "keyword": "телевизор звук есть изображения нет",
        "excerpt": "Как отличить проблему источника сигнала от возможной неисправности подсветки или других узлов.",
        "lead": "Ситуация, когда звук телевизора есть, а экран остаётся тёмным, может иметь несколько причин. По одному симптому нельзя точно определить неисправный узел, но можно выполнить несколько безопасных внешних проверок.",
        "sections": [
            ("Проверьте источник сигнала", [
                "Убедитесь, что выбран правильный HDMI-вход, ТВ-канал или приложение. Проверьте подключение внешней приставки и её питание. Если проблема возникает только с одним источником, причина может быть в нём или в кабеле."
            ]),
            ("Посмотрите, появляется ли меню телевизора", [
                "Попробуйте открыть меню штатной кнопкой пульта. Если меню отображается, проверьте источник сигнала и настройки. Если экран остаётся чёрным во всех режимах, нужна дальнейшая диагностика."
            ]),
            ("Не нажимайте на экран и не разбирайте корпус", [
                "Не пытайтесь давить на матрицу, прогревать корпус или вскрывать телевизор. Внутри могут оставаться опасные напряжения, а неосторожное действие способно увеличить стоимость ремонта."
            ]),
            ("Когда нужна диагностика", [
                "Если звук сохраняется, но изображения нет при любом источнике, возможны проблемы с подсветкой, питанием, платой управления или самой матрицей. Различить их можно только проверкой конкретной модели."
            ]),
            ("Какие сведения подготовить мастеру", [
                "Запишите марку и модель телевизора, опишите, когда пропало изображение, есть ли звук и реагирует ли устройство на пульт. Это поможет организовать первичную диагностику."
            ]),
        ],
        "note": "Не оставляйте устройство включённым при запахе гари, треске, дыме или необычном нагреве. Отключите его безопасным способом и обратитесь за помощью."
    },
    {
        "slug": "kak-umenshit-peregrev-noutbuka",
        "title": "Как снизить перегрев ноутбука и продлить срок его службы",
        "description": "Практические рекомендации по вентиляции, размещению ноутбука, чистоте системы охлаждения и безопасной эксплуатации.",
        "keyword": "перегрев ноутбука",
        "excerpt": "Почему ноутбук перегревается, как правильно его размещать и когда нужна чистка системы охлаждения.",
        "lead": "Ноутбук компактный, поэтому его системе охлаждения особенно важно свободно забирать и выводить воздух. Простые привычки помогают не создавать лишнюю тепловую нагрузку и вовремя замечать проблемы.",
        "sections": [
            ("Работайте на твёрдой ровной поверхности", [
                "Не ставьте ноутбук на одеяло, подушку или мягкую мебель: ткань может перекрывать вентиляционные отверстия. Для длительной работы используйте стол или подходящую подставку, не закрывающую воздухозабор."
            ]),
            ("Не закрывайте вентиляционные отверстия", [
                "Оставляйте свободное пространство вокруг корпуса. Не используйте ноутбук в тесной нише и рядом с источниками сильного тепла."
            ]),
            ("Следите за изменением шума и температуры", [
                "Постоянно работающий на высокой скорости вентилятор, заметные торможения, внезапные выключения или необычный нагрев могут указывать на загрязнение системы охлаждения либо другую неисправность."
            ]),
            ("Не продувайте корпус наугад", [
                "Сильная струя воздуха через отверстия может загнать пыль глубже или раскрутить вентилятор сверх допустимого. Внутреннюю чистку и обслуживание системы охлаждения лучше поручить специалисту."
            ]),
            ("Не забывайте об обновлениях и резервных копиях", [
                "Устанавливайте обновления из надёжных источников и сохраняйте важные файлы в резервной копии. Если ноутбук стал перегреваться после установки программы, проверьте нагрузку приложений и обратитесь к специалисту при повторении проблемы."
            ]),
        ],
        "note": "Допустимые температуры зависят от процессора и модели ноутбука. Не используйте универсальные температурные пороги без проверки спецификации производителя."
    },
    {
        "slug": "profilaktika-domashney-elektroniki",
        "title": "Профилактика домашней электроники: простые правила на каждый день",
        "description": "Как ухаживать за телевизором, компьютером и другой домашней электроникой: питание, вентиляция, пыль и хранение.",
        "keyword": "профилактика домашней электроники",
        "excerpt": "Общие правила ухода за техникой, которые помогают избежать лишней нагрузки и вовремя заметить неполадки.",
        "lead": "Телевизор, компьютер, аудиосистема и другая электроника служат в разных условиях. Но у многих устройств есть общие требования: нормальная вентиляция, аккуратное питание, чистота и отсутствие влаги.",
        "sections": [
            ("Обеспечьте технике вентиляцию", [
                "Не закрывайте вентиляционные отверстия и не ставьте устройства вплотную друг к другу, если это мешает отводу тепла. Не размещайте электронику рядом с батареями и в закрытых влажных местах."
            ]),
            ("Следите за кабелями и розетками", [
                "Не допускайте сильных перегибов кабелей, повреждения изоляции и натяжения разъёмов. Не используйте вилки и розетки с признаками нагрева, искрения или повреждения."
            ]),
            ("Удаляйте пыль снаружи", [
                "Перед внешней очисткой выключите устройство и отключите его от питания, если это предусмотрено безопасной процедурой. Используйте мягкую сухую салфетку. Не заливайте жидкость в корпуса, разъёмы и вентиляционные отверстия."
            ]),
            ("Не игнорируйте первые симптомы", [
                "Повторные перезагрузки, необычный шум, запах, мерцание, пропадание звука или изображения — повод разобраться в причине. Чем раньше выявлена проблема, тем проще оценить безопасные варианты действий."
            ]),
            ("Соблюдайте инструкции производителя", [
                "Режимы работы, допустимая температура, чистящие средства и интервалы обслуживания зависят от конкретного устройства. Руководство к модели важнее универсальных советов."
            ]),
        ],
        "note": "Профилактика снижает риск некоторых проблем, но не исключает естественный износ и внезапные неисправности. Работы внутри корпуса выполняйте только при наличии соответствующей квалификации."
    },
    {
        "slug": "kak-pravilno-razmestit-televizor-doma",
        "title": "Где лучше разместить телевизор дома: вентиляция, свет и безопасность",
        "description": "Что учесть при установке телевизора: расстояние до стены, солнечный свет, отопление, крепление и кабели.",
        "keyword": "правильная установка телевизора",
        "excerpt": "Как выбрать место для телевизора, чтобы не мешать охлаждению и снизить риск механических повреждений.",
        "lead": "Место установки влияет не только на удобство просмотра. От него зависят вентиляция корпуса, защита от случайных ударов, доступ к разъёмам и безопасность кабелей.",
        "sections": [
            ("Оставьте место для охлаждения", [
                "Соблюдайте зазоры, указанные производителем. Не устанавливайте телевизор в закрытый шкаф, если конструкция мебели не обеспечивает необходимую вентиляцию."
            ]),
            ("Избегайте прямого солнца и отопительных приборов", [
                "Длительное воздействие прямых солнечных лучей и близость источников тепла создают неблагоприятные условия. Выберите место, где экран не перегревается и на нём нет сильных бликов."
            ]),
            ("Проверьте устойчивость мебели или крепления", [
                "Подставка должна стоять на ровной устойчивой поверхности. Для настенного монтажа крепление и основание подбирают с учётом массы, размера и рекомендаций производителя. Если есть сомнения в стене или крепеже, обратитесь к специалисту."
            ]),
            ("Организуйте кабели без натяжения", [
                "Не допускайте натяжения HDMI, антенного и сетевого кабелей. Оставьте доступ к разъёмам и не прокладывайте провода там, где их можно задеть или пережимать мебелью."
            ]),
            ("Не размещайте технику во влажной зоне", [
                "Избегайте мест, где на корпус может попадать вода или конденсат. Не ставьте на телевизор ёмкости с жидкостью и не размещайте его рядом с источниками пара."
            ]),
        ],
        "note": "Точные требования к монтажу, зазорам и креплению зависят от модели и конструкции стены. Следуйте инструкции производителя."
    },
    {
        "slug": "kogda-televizoru-nuzhna-diagnostika",
        "title": "Когда телевизору нужна диагностика: признаки, которые не стоит игнорировать",
        "description": "Мерцание, полосы, пропадание звука и самопроизвольные выключения: когда лучше прекратить эксплуатацию телевизора.",
        "keyword": "диагностика телевизора",
        "excerpt": "Какие изменения в работе телевизора могут указывать на неисправность и что сообщить мастеру.",
        "lead": "Не каждая проблема означает серьёзную поломку, но повторяющиеся симптомы не стоит списывать на случайность. Наблюдения владельца помогают мастеру быстрее определить направление диагностики.",
        "sections": [
            ("Мерцание и нестабильная яркость", [
                "Если яркость меняется сама по себе, экран мерцает или изображение периодически пропадает, проверьте настройки и источник сигнала. Если симптом сохраняется в меню телевизора и на разных входах, нужна диагностика."
            ]),
            ("Полосы, пятна и искажения изображения", [
                "Запишите, появляются ли дефекты сразу после включения или возникают через некоторое время. Не нажимайте на экран и не пытайтесь устранить полосы механическим воздействием."
            ]),
            ("Самопроизвольные выключения и перезагрузки", [
                "Проверьте, не перекрыта ли вентиляция и не перегревается ли корпус. Если выключения повторяются, не продолжайте длительную эксплуатацию без выяснения причины."
            ]),
            ("Запах, дым, треск или искрение", [
                "При запахе гари, дыме, искрении или необычном треске прекратите использование. Отключайте питание только если это можно сделать безопасно; не касайтесь повреждённых кабелей и корпуса при признаках электрической опасности."
            ]),
            ("Что сообщить мастеру", [
                "Подготовьте точную модель, описание симптома, примерное время его появления и сведения о подключённых устройствах. Не разбирайте телевизор перед обращением."
            ]),
        ],
        "note": "Внутри телевизора могут сохраняться опасные напряжения даже после отключения от сети. Не вскрывайте корпус самостоятельно."
    },
)


def _truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _interval_days(env: Mapping[str, Any]) -> int:
    try:
        value = int(env.get("ZMELOV_NEWS_INTERVAL_DAYS") or DEFAULT_INTERVAL_DAYS)
    except (TypeError, ValueError):
        value = DEFAULT_INTERVAL_DAYS
    return max(MIN_INTERVAL_DAYS, min(MAX_INTERVAL_DAYS, value))


def _article_url(slug: str) -> str:
    return NEWS_URL + slug + ".html"


def _seo_title(article: Mapping[str, Any]) -> str:
    title = str(article["title"]).strip()
    if ":" in title:
        prefix = title.split(":", 1)[0].strip()
        if 28 <= len(prefix) <= 60:
            return prefix
    if len(title) <= 60:
        return title
    shortened = title[:60].rsplit(" ", 1)[0].rstrip(" ,:;—-")
    return shortened or title[:60]


def _seo_description(article: Mapping[str, Any]) -> str:
    description = " ".join(str(article["description"]).split())
    if len(description) <= 160:
        return description
    shortened = description[:160].rsplit(" ", 1)[0].rstrip(" ,:;—-")
    return shortened or description[:160]


def render_article_html(
    article: Mapping[str, Any], published: date, *, image_url: str = "", inline_image_urls: list[str] | None = None
) -> str:
    slug = str(article["slug"])
    title = str(article["title"])
    seo_title = _seo_title(article)
    description = _seo_description(article)
    canonical = _article_url(slug)
    schema = {
        "@context": "https://schema.org",
        "@type": "Article",
        "headline": title,
        "description": description,
        "datePublished": published.isoformat(),
        "dateModified": published.isoformat(),
        "inLanguage": "ru",
        "author": {"@type": "Organization", "name": "Армавиртелеремонт"},
        "publisher": {"@type": "Organization", "name": "Армавиртелеремонт"},
        "mainEntityOfPage": canonical,
        **({"image": [image_url] + list(inline_image_urls or [])} if image_url else {}),
    }
    body: list[str] = []
    if image_url:
        body.append(
            '<figure class="article-cover"><img src="' + escape(image_url, quote=True)
            + '" alt="' + escape(str(article.get("image_alt") or title), quote=True)
            + '" loading="eager" decoding="async"><figcaption>'
            + escape(str(article.get("image_caption") or title)) + '</figcaption></figure>'
        )
    body.append(f'<p class="lead">{escape(str(article["lead"]))}</p>')
    for heading, paragraphs in article.get("sections", []):
        body.append(f"<h2>{escape(str(heading))}</h2>")
        body.extend(f"<p>{escape(str(paragraph))}</p>" for paragraph in paragraphs)
    for extra_url in inline_image_urls or []:
        body.append(
            '<figure class="article-inline-image"><img src="' + escape(extra_url, quote=True)
            + '" alt="' + escape(str(article.get("image_alt") or title), quote=True)
            + '" loading="lazy" decoding="async"></figure>'
        )
    body.extend([
        f'<div class="note"><strong>Важно:</strong> {escape(str(article["note"]))}</div>',
        '<h2>Практический вывод</h2>',
        '<p>Если техника стала работать нестабильно, не откладывайте выяснение причины и не вскрывайте корпус самостоятельно. Подробности о мастерской и способах обращения смотрите на <a href="../">главной странице Армавиртелеремонта</a>.</p>',
        '<p><a href="./">Другие новости и полезные материалы</a></p>',
    ])
    return f"""<!doctype html>
<html lang="ru"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(seo_title)}</title>
<meta name="description" content="{escape(description, quote=True)}">
<link rel="canonical" href="{escape(canonical, quote=True)}">
<meta name="robots" content="index,follow">
<meta property="og:type" content="article"><meta property="og:title" content="{escape(title, quote=True)}"><meta property="og:description" content="{escape(description, quote=True)}">
{(f'<meta property="og:image" content="{escape(image_url, quote=True)}"><meta name="twitter:card" content="summary_large_image"><meta name="twitter:image" content="{escape(image_url, quote=True)}">' if image_url else "")}
<script type="application/ld+json">{json.dumps(schema, ensure_ascii=False, separators=(",", ":"))}</script>
<style>
:root{{--accent:#ff6600;--bg:#f8fafc;--ink:#1e293b;--muted:#64748b;--line:#e2e8f0}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.75 Inter,Arial,sans-serif}}
.wrap{{max-width:900px;margin:auto;padding:0 22px}}header{{padding:26px 0 32px;border-bottom:1px solid var(--line);background:#fff}}
.back{{color:var(--accent);font-weight:800;text-decoration:none}}.eyebrow{{margin:34px 0 8px;color:var(--accent);font-size:.8rem;font-weight:800;letter-spacing:.07em}}
h1{{font-size:clamp(1.9rem,5vw,3rem);line-height:1.2;margin:10px 0 16px}}.meta{{color:var(--muted);font-size:.9rem}}
.lead{{font-size:1.15rem;color:#475569}}.article-body{{padding:34px 0 60px}}.article-body h2{{font-size:1.35rem;line-height:1.35;margin:34px 0 10px}}
.article-body p{{color:#334155}}.article-cover{{margin:0 0 28px}}.article-cover img,.article-inline-image img{{display:block;width:100%;height:auto;max-height:620px;object-fit:contain;border-radius:16px}}.article-inline-image{{margin:26px 0}}.article-cover figcaption{{color:var(--muted);font-size:.85rem;margin-top:8px}}.note{{border-left:4px solid var(--accent);background:#fff;padding:16px 20px;margin:24px 0}}
a{{color:#c2410c}}footer{{border-top:1px solid var(--line);padding:24px 0;color:var(--muted);font-size:.9rem}}
</style></head><body>
<header><div class="wrap"><a class="back" href="./">← Ко всем материалам</a><p class="eyebrow">СОВЕТЫ МАСТЕРА</p>
<h1>{escape(title)}</h1><p class="meta"><time datetime="{published.isoformat()}">{published.strftime("%d.%m.%Y")}</time> · Профилактика и эксплуатация</p></div></header>
<main class="wrap article-body">
{''.join(body)}
</main><footer><div class="wrap">Армавиртелеремонт · Практические советы по эксплуатации и ремонту телевизоров.</div></footer>
</body></html>"""


def _parse_feed(content: str) -> list[dict[str, Any]]:
    parsed = json.loads(content or "[]")
    if not isinstance(parsed, list):
        raise ValueError("news/feed.json должен содержать JSON-массив.")
    return [dict(item) for item in parsed if isinstance(item, Mapping)]


def _latest_publication(items: list[Mapping[str, Any]]) -> date | None:
    dates: list[date] = []
    for item in items:
        try:
            dates.append(date.fromisoformat(str(item.get("date") or "")[:10]))
        except ValueError:
            continue
    return max(dates) if dates else None


def _build_feed(
    items: list[dict[str, Any]], article: Mapping[str, Any], published: date,
    *, image_url: str = "",
) -> str:
    slug = str(article["slug"])
    url = slug + ".html"
    updated = [item for item in items if str(item.get("url") or "") != url]
    updated.insert(0, {
        "title": str(article["title"]),
        "seo_title": _seo_title(article),
        "date": published.isoformat(),
        "excerpt": str(article["excerpt"]),
        "url": url,
        **({"image": image_url} if image_url else {}),
    })
    return json.dumps(updated, ensure_ascii=False, indent=2) + "\n"


def _build_rss(content: str, article: Mapping[str, Any], published: date) -> str:
    root = ET.fromstring(content)
    channel = root.find("channel")
    if channel is None:
        raise ValueError("В news/rss.xml отсутствует channel.")
    url = _article_url(str(article["slug"]))
    for item in list(channel.findall("item")):
        link = item.findtext("link", default="")
        if link == url:
            channel.remove(item)
    item = ET.Element("item")
    for tag, value in (
        ("title", str(article["title"])),
        ("link", url),
        ("guid", url),
        ("pubDate", format_datetime(datetime.combine(published, datetime.min.time(), tzinfo=timezone.utc))),
        ("description", str(article["excerpt"])),
    ):
        child = ET.SubElement(item, tag)
        child.text = value
    channel.insert(0, item)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def _build_sitemap(content: str, article: Mapping[str, Any], published: date) -> str:
    namespace = "http://www.sitemaps.org/schemas/sitemap/0.9"
    ET.register_namespace("", namespace)
    root = ET.fromstring(content)
    url = _article_url(str(article["slug"]))
    loc_tag = f"{{{namespace}}}loc"
    lastmod_tag = f"{{{namespace}}}lastmod"
    for entry in list(root):
        if entry.findtext(loc_tag, default="") == url:
            root.remove(entry)
    entry = ET.SubElement(root, f"{{{namespace}}}url")
    ET.SubElement(entry, loc_tag).text = url
    ET.SubElement(entry, lastmod_tag).text = published.isoformat()
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def _verify_public_article(url: str, expected_title: str, expected_image_url: str = "") -> bool:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "AI-MEDIA-PRO-Zmeelov-News/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            if int(getattr(response, "status", 200)) != 200:
                return False
            source = response.read(1_000_000).decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError):
        return False
    match = re.search(r"<title\b[^>]*>(.*?)</title\s*>", source, re.I | re.S)
    if not match:
        return False
    observed = " ".join(html_lib.unescape(re.sub(r"<[^>]*>", " ", match.group(1))).split())
    expected = " ".join(expected_title.split())
    return observed == expected and (not expected_image_url or expected_image_url in source)


def _verify_public_image(url: str) -> bool:
    request = urllib.request.Request(url, headers={"User-Agent": "AI-MEDIA-PRO-Zmeelov-News/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            content_type = str(response.headers.get("Content-Type") or "").lower()
            sample = response.read(16)
            return int(getattr(response, "status", 200)) == 200 and content_type.startswith("image/") and bool(sample)
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def _verify_github_binary_file(*, owner: str, repo: str, branch: str, path: str, token: str, expected: bytes) -> bool:
    encoded_path = urllib.parse.quote(path, safe="/")
    query = urllib.parse.urlencode({"ref": branch})
    response = _github_request(_api_url(owner, repo, f"contents/{encoded_path}?{query}"), token=token)
    if response.get("type") != "file" or not response.get("content"):
        return False
    try:
        return base64.b64decode(response["content"]) == expected
    except Exception:
        return False


def _api_url(owner: str, repo: str, suffix: str) -> str:
    return f"https://api.github.com/repos/{owner}/{repo}/{suffix.lstrip('/')}"


def _atomic_commit(
    *, owner: str, repo: str, branch: str, token: str,
    files: Mapping[str, str], message: str,
    binary_files: Mapping[str, bytes] | None = None,
) -> str:
    from .seo_change_workflow import _github_request

    ref = _github_request(_api_url(owner, repo, f"git/ref/heads/{urllib.parse.quote(branch, safe='')}"), token=token)
    parent_sha = str((ref.get("object") or {}).get("sha") or "")
    if not parent_sha:
        raise RuntimeError("GitHub не вернул текущий SHA ветки новостей.")
    parent = _github_request(_api_url(owner, repo, f"git/commits/{parent_sha}"), token=token)
    base_tree = str((parent.get("tree") or {}).get("sha") or "")
    if not base_tree:
        raise RuntimeError("GitHub не вернул базовое дерево сайта.")
    tree_items = []
    blob_sources: list[tuple[str, dict[str, str]]] = [
        (path, {"content": content, "encoding": "utf-8"})
        for path, content in files.items()
    ]
    for path, content in (binary_files or {}).items():
        blob_sources.append((path, {
            "content": base64.b64encode(content).decode("ascii"),
            "encoding": "base64",
        }))
    for path, blob_payload in blob_sources:
        blob = _github_request(
            _api_url(owner, repo, "git/blobs"), token=token, method="POST",
            payload=blob_payload,
        )
        blob_sha = str(blob.get("sha") or "")
        if not blob_sha:
            raise RuntimeError("GitHub не подтвердил подготовку одного из файлов публикации.")
        tree_items.append({"path": path, "mode": "100644", "type": "blob", "sha": blob_sha})
    tree = _github_request(
        _api_url(owner, repo, "git/trees"), token=token, method="POST",
        payload={"base_tree": base_tree, "tree": tree_items},
    )
    tree_sha = str(tree.get("sha") or "")
    if not tree_sha:
        raise RuntimeError("GitHub не вернул SHA нового дерева публикации.")
    commit = _github_request(
        _api_url(owner, repo, "git/commits"), token=token, method="POST",
        payload={"message": message, "tree": tree_sha, "parents": [parent_sha]},
    )
    commit_sha = str(commit.get("sha") or "")
    if not commit_sha:
        raise RuntimeError("GitHub не подтвердил создание коммита публикации.")
    _github_request(
        _api_url(owner, repo, f"git/refs/heads/{urllib.parse.quote(branch, safe='')}"),
        token=token, method="PATCH",
        payload={"sha": commit_sha, "force": False},
    )
    return commit_sha


def _normalize_custom_article(payload: Mapping[str, Any]) -> dict[str, Any]:
    title = " ".join(str(payload.get("title") or "").split())
    slug = str(payload.get("slug") or "").strip().lower()
    description = " ".join(str(payload.get("description") or "").split())
    keyword = " ".join(str(payload.get("keyword") or "").split())
    paragraphs = [" ".join(part.split()) for part in re.split(r"\n\s*\n", str(payload.get("body") or "").strip()) if part.strip()]
    if not title or len(title) > 140:
        raise ValueError("Укажите заголовок длиной не более 140 символов.")
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug) or len(slug) > 90:
        raise ValueError("URL-адрес должен содержать только латинские буквы, цифры и дефисы.")
    if len(description) < 40:
        raise ValueError("SEO-описание должно содержать не менее 40 символов.")
    if len(paragraphs) < 2:
        raise ValueError("Добавьте текст статьи минимум из двух абзацев.")
    return {
        "slug": slug, "title": title, "description": description,
        "keyword": keyword or title, "excerpt": paragraphs[0][:220],
        "lead": paragraphs[0], "sections": [("Материал", paragraphs[1:])],
        "note": str(payload.get("note") or "Материал носит информационный характер. При неисправности техники обратитесь к специалисту."),
        "image_alt": str(payload.get("image_alt") or title),
        "image_caption": str(payload.get("image_caption") or title),
    }


def maybe_publish_due_article(
    env: Mapping[str, Any],
    *,
    now: datetime | None = None,
    force: bool = False,
    expected_slug: str | None = None,
    article_payload: Mapping[str, Any] | None = None,
    image_bytes: bytes | None = None,
    image_extension: str = "",
    image_assets: list[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Publish one prepared article on schedule, or on an explicit manual request.

    Scheduled publishing requires ZMELOV_AUTO_PUBLISH_NEWS=true. A manual request
    may bypass the date gate, but still requires the repository-scoped token and
    uses the same conflict checks and atomic commit path.
    """
    if not force and not _truthy(env.get("ZMELOV_AUTO_PUBLISH_NEWS")):
        return {"status": "disabled", "reason": "ZMELOV_AUTO_PUBLISH_NEWS is not enabled"}
    token = str(env.get("ZMELOV_NEWS_GITHUB_TOKEN") or "").strip()
    if not token:
        return {"status": "paused_by_configuration", "reason": "missing_ZMELOV_NEWS_GITHUB_TOKEN"}

    current_value = now or datetime.now(timezone.utc)
    if current_value.tzinfo is None:
        current_value = current_value.replace(tzinfo=timezone.utc)
    current = current_value.astimezone(MOSCOW)
    today = current.date()
    interval = _interval_days(env)
    owner, repo = REPOSITORY.split("/", 1)
    from .seo_change_workflow import read_github_page_file

    targets = {
        "feed": {"owner": owner, "repo": repo, "path": "news/feed.json", "branch": BRANCH},
        "rss": {"owner": owner, "repo": repo, "path": "news/rss.xml", "branch": BRANCH},
        "sitemap": {"owner": owner, "repo": repo, "path": "sitemap.xml", "branch": BRANCH},
    }
    feed_text, _ = read_github_page_file(targets["feed"], token=token)
    feed_items = _parse_feed(feed_text)
    last_date = _latest_publication(feed_items)
    if last_date:
        due_date = last_date + timedelta(days=interval)
        latest = max(feed_items, key=lambda item: str(item.get("date") or ""))
        latest_url = str(latest.get("url") or "")
        public_ok = (
            _verify_public_article(
                urllib.parse.urljoin(NEWS_URL, latest_url),
                str(latest.get("seo_title") or ""),
            )
            if latest_url and latest.get("seo_title") else None
        )
        if public_ok is False:
            return {
                "status": "verification_pending",
                "last_publication": last_date.isoformat(),
                "next_due_date": due_date.isoformat(),
                "interval_days": interval,
                "days_until_due": max(0, (due_date - today).days),
                "latest_public_article_verified": False,
            }
        if today < due_date and not force:
            return {
                "status": "not_due",
                "last_publication": last_date.isoformat(),
                "next_due_date": due_date.isoformat(),
                "interval_days": interval,
                "days_until_due": (due_date - today).days,
                "latest_public_article_verified": public_ok,
            }

    published_slugs = {
        str(item.get("url") or "").rsplit("/", 1)[-1].removesuffix(".html")
        for item in feed_items
    }
    article = _normalize_custom_article(article_payload) if article_payload else next(
        (item for item in ARTICLE_LIBRARY if item["slug"] not in published_slugs), None
    )
    if article and article["slug"] in published_slugs:
        return {"status": "duplicate", "reason": "article_slug_already_published"}
    assets = list(image_assets or [])
    if image_bytes is not None:
        assets = [{"bytes": image_bytes, "extension": image_extension}]
    if len(assets) > 3:
        return {"status": "invalid_image", "reason": "maximum_three_images"}
    total_image_bytes = 0
    normalized_assets: list[dict[str, Any]] = []
    for asset in assets:
        raw = asset.get("bytes")
        extension = str(asset.get("extension") or "").lower()
        if not isinstance(raw, bytes) or not raw:
            return {"status": "invalid_image", "reason": "empty_image"}
        total_image_bytes += len(raw)
        if extension not in {"jpg", "png", "webp"}:
            return {"status": "invalid_image", "reason": "unsupported_image_type"}
        signatures = {
            "jpg": raw.startswith(b"\xff\xd8\xff"),
            "png": raw.startswith(b"\x89PNG\r\n\x1a\n"),
            "webp": raw.startswith(b"RIFF") and raw[8:12] == b"WEBP",
        }
        if not signatures.get(extension):
            return {"status": "invalid_image", "reason": "file_signature_does_not_match_extension"}
        normalized_assets.append({"bytes": raw, "extension": extension})
    if total_image_bytes > 1_000_000:
        return {"status": "invalid_image", "reason": "combined_images_must_be_under_1mb"}
    if article is None:
        return {"status": "queue_exhausted", "published_count": len(published_slugs)}
    if expected_slug and str(article["slug"]) != str(expected_slug):
        return {
            "status": "preview_changed",
            "expected_slug": str(expected_slug),
            "next_slug": str(article["slug"]),
            "reason": "public_preview_does_not_match_current_repository_queue",
        }

    article_path = "news/" + str(article["slug"]) + ".html"
    image_paths = [
        "news/images/" + str(article["slug"]) + ("" if index == 1 else f"-{index}") + "." + item["extension"]
        for index, item in enumerate(normalized_assets, start=1)
    ]
    image_urls = [NEWS_URL + path.removeprefix("news/") for path in image_paths]
    image_url = image_urls[0] if image_urls else ""
    article_target = {"owner": owner, "repo": repo, "path": article_path, "branch": BRANCH}
    try:
        read_github_page_file(article_target, token=token)
    except RuntimeError as exc:
        if "HTTP 404" not in str(exc):
            raise
    else:
        return {
            "status": "conflict",
            "reason": "article_file_already_exists_but_is_not_listed_in_feed",
            "path": article_path,
        }

    rss_text, _ = read_github_page_file(targets["rss"], token=token)
    sitemap_text, _ = read_github_page_file(targets["sitemap"], token=token)
    article_html = render_article_html(article, today, image_url=image_url, inline_image_urls=image_urls[1:])
    files = {
        article_path: article_html,
        "news/feed.json": _build_feed(feed_items, article, today, image_url=image_url),
        "news/rss.xml": _build_rss(rss_text, article, today),
        "sitemap.xml": _build_sitemap(sitemap_text, article, today),
    }
    # Re-read the shared indexes immediately before commit. If an editor or
    # another publisher changed them, stop rather than replacing newer content.
    original_sources = {
        "news/feed.json": feed_text,
        "news/rss.xml": rss_text,
        "sitemap.xml": sitemap_text,
    }
    for path, original in original_sources.items():
        current_source, _ = read_github_page_file(
            {"owner": owner, "repo": repo, "path": path, "branch": BRANCH},
            token=token,
        )
        if current_source != original:
            return {
                "status": "conflict",
                "reason": "news_feed_or_index_changed_during_preparation",
                "path": path,
            }
    commit_sha = _atomic_commit(
        owner=owner, repo=repo, branch=BRANCH, token=token,
        files=files,
        binary_files={path: item["bytes"] for path, item in zip(image_paths, normalized_assets)} or None,
        message="News: " + str(article["title"]),
    )

    verified = True
    for path, expected in files.items():
        actual, _ = read_github_page_file(
            {"owner": owner, "repo": repo, "path": path, "branch": BRANCH},
            token=token,
        )
        if actual != expected:
            verified = False
            break
    github_image_verified = all(
        _verify_github_binary_file(owner=owner, repo=repo, branch=BRANCH, path=path, token=token, expected=item["bytes"])
        for path, item in zip(image_paths, normalized_assets)
    )
    public_image_verified = all(_verify_public_image(url) for url in image_urls)
    public_verified = (
        _verify_public_article(_article_url(str(article["slug"])), _seo_title(article), expected_image_url=image_url)
        if verified else False
    )
    return {
        "status": "published" if verified and public_verified and github_image_verified and public_image_verified else "verification_pending",
        "title": str(article["title"]),
        "keyword": str(article["keyword"]),
        "article_url": _article_url(str(article["slug"])),
        "published_date": today.isoformat(),
        "next_due_date": (today + timedelta(days=interval)).isoformat(),
        "interval_days": interval,
        "commit_sha": commit_sha,
        "repository_verified": verified,
        "text_verified": verified and public_verified,
        "feed_verified": verified,
        "image_verified": github_image_verified and public_image_verified,
        "public_site_verified": public_verified and public_image_verified,
        "image_url": image_url,
        "image_urls": image_urls,
        "generation_mode": "user_supplied_article" if article_payload else "curated_local_article_library",
        "generation_mode": "curated_local_article_library",
        "external_ai_api_called": False,
        "paid_api_used": False,
    }
