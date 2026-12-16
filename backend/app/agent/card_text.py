"""The fixed wording of ``cards.py`` and of the output guard, in 4 languages (REQ-060-12).

**Operators.** ``>=``, ``>``, ``<=`` and ``<`` have a template each, for numbers and for dates
(:func:`number_bound`, :func:`date_bound`). A caller names the operator, it never writes a
comparison itself. Rules have inclusive bounds only, so a requirement uses ``>=`` and ``<=``;
the strict ones say why a value failed ("yours 75, less than 80"). Date templates say whether
the day itself counts, because "after" alone is read both ways.

Uzbek is written in Latin letters only. The 030 push templates (``notify/messages``) are a
contract of their own and stay as they are.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from typing import Literal

from app.schemas.agent import SlotName
from app.schemas.common import Industry, Lang
from app.schemas.eligibility import EligibilityStatus

__all__ = [
    "Operator",
    "NUMBER_BOUND",
    "DATE_BOUND",
    "INDUSTRY",
    "FIELD",
    "STATUS",
    "TEXT",
    "text",
    "number_bound",
    "date_bound",
    "neutral_text",
    "clarify_question",
]

Operator = Literal[">=", ">", "<=", "<"]

_Texts = dict[Lang, str]

NUMBER_BOUND: dict[Operator, _Texts] = {
    ">=": {"uz": "kamida {v}", "ru": "не менее {v}", "ko": "{v} 이상", "en": "at least {v}"},
    ">": {"uz": "{v} dan ortiq", "ru": "более {v}", "ko": "{v} 초과", "en": "more than {v}"},
    "<=": {"uz": "koʻpi bilan {v}", "ru": "не более {v}", "ko": "{v} 이하", "en": "at most {v}"},
    "<": {"uz": "{v} dan kam", "ru": "менее {v}", "ko": "{v} 미만", "en": "less than {v}"},
}
DATE_BOUND: dict[Operator, _Texts] = {
    ">=": {
        "uz": "{v} yoki undan keyin",
        "ru": "{v} или позже",
        "ko": "{v} 또는 그 뒤(당일 포함)",
        "en": "on or after {v}",
    },
    ">": {
        "uz": "{v} dan keyin (shu kunning oʻzi kirmaydi)",
        "ru": "позже {v} (сам день не входит)",
        "ko": "{v}보다 뒤(당일 제외)",
        "en": "after {v} (not on that day)",
    },
    "<=": {
        "uz": "{v} yoki undan oldin",
        "ru": "{v} или раньше",
        "ko": "{v} 또는 그 전(당일 포함)",
        "en": "on or before {v}",
    },
    "<": {
        "uz": "{v} dan oldin (shu kunning oʻzi kirmaydi)",
        "ru": "раньше {v} (сам день не входит)",
        "ko": "{v}보다 앞(당일 제외)",
        "en": "before {v} (not on that day)",
    },
}

INDUSTRY: dict[Industry, _Texts] = {
    "manufacturing": {
        "uz": "Ishlab chiqarish",
        "ru": "Производство",
        "ko": "제조업",
        "en": "Manufacturing",
    },
    "construction": {"uz": "Qurilish", "ru": "Строительство", "ko": "건설업", "en": "Construction"},
    "agriculture": {
        "uz": "Qishloq xoʻjaligi va chorvachilik",
        "ru": "Сельское хозяйство и животноводство",
        "ko": "농축산업",
        "en": "Agriculture and livestock",
    },
    "fishery": {"uz": "Baliqchilik", "ru": "Рыболовство", "ko": "어업", "en": "Fishery"},
    "service": {"uz": "Xizmat koʻrsatish", "ru": "Сфера услуг", "ko": "서비스업", "en": "Service"},
}

FIELD: dict[SlotName, _Texts] = {
    "registered_ym": {
        "uz": "Bazaga roʻyxatga olingan yil va oy",
        "ru": "Год и месяц внесения в реестр",
        "ko": "명부 등록 연·월",
        "en": "Year and month of roster registration",
    },
    "industry": {"uz": "Soha", "ru": "Отрасль", "ko": "업종", "en": "Industry"},
    "eps_topik_score": {
        "uz": "EPS-TOPIK bali",
        "ru": "Балл EPS-TOPIK",
        "ko": "EPS-TOPIK 점수",
        "en": "EPS-TOPIK score",
    },
    "birth_year": {
        "uz": "Tugʻilgan yil",
        "ru": "Год рождения",
        "ko": "출생 연도",
        "en": "Birth year",
    },
}

STATUS: dict[EligibilityStatus, _Texts] = {
    "eligible": {
        "uz": "✅ Eʼlonda yozilgan shartlarga mos (bu tanlanganingizni bildirmaydi)",
        "ru": "✅ Соответствует условиям объявления (это не означает, что вас отобрали)",
        "ko": "✅ 공지에 적힌 조건에 맞음(선발을 뜻하지 않습니다)",
        "en": "✅ Meets the conditions in the notice (this does not mean you are selected)",
    },
    "needs_check": {
        "uz": "❓ Tekshirish kerak boʻlgan shartlar bor",
        "ru": "❓ Есть условия, которые нужно проверить",
        "ko": "❓ 확인이 필요한 조건이 있음",
        "en": "❓ Some conditions need checking",
    },
    "not_eligible": {
        "uz": "❌ Eʼlonda yozilgan shartlarga mos emas",
        "ru": "❌ Не соответствует условиям объявления",
        "ko": "❌ 공지에 적힌 조건에 맞지 않음",
        "en": "❌ Does not meet the conditions in the notice",
    },
}

TEXT: dict[str, _Texts] = {
    # footers
    "no_brokerage": {
        "uz": "Bu xizmat tanlov yoki ariza topshirishni siz uchun bajarmaydi. Hujjatlarni "
        "agentlik filialiga oʻzingiz topshirasiz.",
        "ru": "Сервис не проводит отбор и не подаёт документы за вас. Документы вы сами "
        "сдаёте в отделение агентства.",
        "ko": "이 서비스는 선발·접수를 대신하지 않습니다. 서류는 본인이 이주청 지부에 직접 냅니다.",
        "en": "This service does not select candidates or apply for you. You hand in the "
        "documents yourself at an agency branch.",
    },
    "demo_clock": {
        "uz": "Namoyish sanasi: {date}",
        "ru": "Демонстрационная дата: {date}",
        "ko": "시연 기준일: {date}",
        "en": "Demo date: {date}",
    },
    # notice dates
    "published": {
        "uz": "Eʼlon qilingan: {date}",
        "ru": "Опубликовано: {date}",
        "ko": "공지일: {date}",
        "en": "Published: {date}",
    },
    "opens": {
        "uz": "Qabul boshlanishi: {date}",
        "ru": "Начало приёма: {date}",
        "ko": "접수 시작: {date}",
        "en": "Applications open: {date}",
    },
    "deadline": {
        "uz": "Muddat: {date} ({days} kun qoldi)",
        "ru": "Срок подачи: {date} (осталось дней: {days})",
        "ko": "마감: {date} ({days}일 남음)",
        "en": "Deadline: {date} (days left: {days})",
    },
    "deadline_today": {
        "uz": "Muddat: {date} (bugun oxirgi kun)",
        "ru": "Срок подачи: {date} (сегодня последний день)",
        "ko": "마감: {date} (오늘이 마지막 날)",
        "en": "Deadline: {date} (today is the last day)",
    },
    "deadline_closed": {
        "uz": "Muddat: {date} (qabul tugagan)",
        "ru": "Срок подачи: {date} (приём завершён)",
        "ko": "마감: {date} (접수 종료)",
        "en": "Deadline: {date} (closed)",
    },
    "deadline_unknown": {
        "uz": "Muddat: eʼlonda koʻrsatilmagan",
        "ru": "Срок подачи: в объявлении не указан",
        "ko": "마감: 공지에 없음",
        "en": "Deadline: not given in the notice",
    },
    "may_change": {
        "uz": "Eʼlonda jadval oʻzgarishi mumkinligi yozilgan",
        "ru": "В объявлении сказано, что сроки могут измениться",
        "ko": "공지에 일정이 바뀔 수 있다고 적혀 있습니다",
        "en": "The notice says that the schedule may change",
    },
    # conditions
    "conditions": {"uz": "Shartlar:", "ru": "Условия:", "ko": "조건:", "en": "Conditions:"},
    "any_of": {
        "uz": "Quyidagilardan biri yetarli:",
        "ru": "Достаточно одного из условий:",
        "ko": "다음 중 하나면 됩니다:",
        "en": "One of these is enough:",
    },
    "label_expiry": {
        "uz": "Roʻyxatdagi amal qilish muddati tugashi",
        "ru": "Окончание срока в реестре",
        "ko": "명부 효력 만료일",
        "en": "Roster registration expires",
    },
    "label_birth": {
        "uz": "Tugʻilgan sana",
        "ru": "Дата рождения",
        "ko": "생년월일",
        "en": "Date of birth",
    },
    "range": {
        "uz": "{a} dan {b} gacha (ikkala kun ham kiradi)",
        "ru": "с {a} по {b} (оба дня включительно)",
        "ko": "{a}부터 {b}까지(양 끝 날 포함)",
        "en": "from {a} to {b} (both days included)",
    },
    "on_list": {
        "uz": "Ismingiz eʼlonga ilova qilingan roʻyxatda bor",
        "ru": "Ваше имя есть в списке к объявлению",
        "ko": "공지에 딸린 명단에 이름이 있음",
        "en": "Your name is on the list of the notice",
    },
    "registration_pending": {
        "uz": "Bazaga kiritish uchun hujjatlar koʻrib chiqilmoqda",
        "ru": "Документы для внесения в реестр на рассмотрении",
        "ko": "명부 등록 심사가 진행 중임",
        "en": "Registration on the roster is still being approved",
    },
    "other": {
        "uz": "Avtomatik tekshirib boʻlmaydigan shart",
        "ru": "Условие, которое нельзя проверить автоматически",
        "ko": "자동으로 확인할 수 없는 조건",
        "en": "A condition that cannot be checked automatically",
    },
    "inferred": {
        "uz": "eʼlonda aniq mezon yoʻq, taxminiy hisob",
        "ru": "точного критерия в объявлении нет, расчёт приблизительный",
        "ko": "공지에 정확한 기준이 없어 추정한 값",
        "en": "the notice gives no exact rule, this is an estimate",
    },
    "passed_by_list": {
        "uz": "sanangiz boʻyicha emas, roʻyxatda borligingizni belgilaganingiz uchun bajarilgan "
        "deb olindi",
        "ru": "засчитано, потому что вы отметили, что есть в списке, а не по вашей дате",
        "ko": "내 날짜가 아니라, 명단에 있다고 답한 것을 근거로 충족 처리함",
        "en": "counted as met because you said that you are on the list, not because of your date",
    },
    "quote": {
        "uz": "Asl matn: “{quote}”",
        "ru": "Оригинал: «{quote}»",
        "ko": "원문: “{quote}”",
        "en": "Original: “{quote}”",
    },
    "withheld": {
        "uz": "Matnning bir qismi bu yerda koʻrsatilmadi. Asl eʼlonni oching.",
        "ru": "Часть текста здесь не показана. Откройте оригинал объявления.",
        "ko": "일부 문구는 여기에 싣지 않았습니다. 원문 공지를 확인하세요.",
        "en": "Some of the text is not shown here. Open the original notice.",
    },
    # why a condition did not pass
    "yours": {"uz": "sizda {v}", "ru": "у вас {v}", "ko": "내 값 {v}", "en": "yours {v}"},
    "missing": {
        "uz": "maʼlumot kiritilmagan",
        "ru": "данные не указаны",
        "ko": "입력하지 않음",
        "en": "not given",
    },
    "boundary_expiry": {
        "uz": "chegara shu oraliqda, aniq tugash sanasi kerak",
        "ru": "граница внутри этого периода, нужна точная дата окончания",
        "ko": "기준일이 이 기간 안에 있어 정확한 만료일이 필요함",
        "en": "the limit falls inside this period, the exact expiry date is needed",
    },
    "boundary_birth": {
        "uz": "chegara shu yilda, tugʻilgan kuningizni asl eʼlon bilan oʻzingiz solishtiring",
        "ru": "граница в этом году, сами сверьте день рождения с оригиналом",
        "ko": "기준일이 이 해 안에 있으니 생일을 원문과 직접 비교하세요",
        "en": "the limit falls in this year, compare your birthday with the original yourself",
    },
    "not_on_list": {
        "uz": "roʻyxatda yoʻq deb belgilagansiz",
        "ru": "вы отметили, что вас нет в списке",
        "ko": "명단에 없다고 답함",
        "en": "you said that you are not on it",
    },
    "list_unknown": {
        "uz": "roʻyxatni asl eʼlondan oʻzingiz tekshiring",
        "ru": "проверьте список в оригинале сами",
        "ko": "원문의 명단을 직접 확인하세요",
        "en": "check the list in the original yourself",
    },
    "already_registered": {
        "uz": "siz allaqachon roʻyxatdasiz ({v})",
        "ru": "вы уже в реестре ({v})",
        "ko": "이미 명부에 등록됨({v})",
        "en": "you are already registered ({v})",
    },
    "read_original": {
        "uz": "asl eʼlonni oʻqing",
        "ru": "прочитайте оригинал",
        "ko": "원문을 확인하세요",
        "en": "read the original",
    },
    "already_selected": {
        "uz": "Maʼlumotlaringizda mehnat shartnomasini olganingiz belgilangan",
        "ru": "В ваших данных отмечено, что вы уже получили трудовой договор",
        "ko": "내 정보에 근로계약을 받았다고 표시돼 있습니다",
        "en": "Your profile says that you already have a work contract",
    },
    "no_conditions": {
        "uz": "Eʼlonda tekshiriladigan shart topilmadi. Asl eʼlonni oʻqing.",
        "ru": "В объявлении не найдено условий для проверки. Прочитайте оригинал.",
        "ko": "공지에서 확인할 조건을 찾지 못했습니다. 원문을 확인하세요.",
        "en": "No conditions to check were found in the notice. Read the original.",
    },
    "simulated": {
        "uz": "Shu maʼlumotlar boʻyicha hisoblandi (saqlanmaydi): {facts}",
        "ru": "Рассчитано по этим данным (не сохраняются): {facts}",
        "ko": "다음 값으로 계산함(저장하지 않음): {facts}",
        "en": "Checked with these facts (not saved): {facts}",
    },
    # notice card
    "documents": {
        "uz": "Kerakli hujjatlar (asl matn):",
        "ru": "Нужные документы (текст оригинала):",
        "ko": "필요 서류(원문):",
        "en": "Documents needed (original text):",
    },
    "submit_where": {
        "uz": "Topshirish joyi (asl matn): “{quote}”",
        "ru": "Куда сдавать (текст оригинала): «{quote}»",
        "ko": "내는 곳(원문): “{quote}”",
        "en": "Where to hand in (original text): “{quote}”",
    },
    # profile card
    "profile": {
        "uz": "Saqlangan maʼlumotlaringiz",
        "ru": "Ваши сохранённые данные",
        "ko": "저장된 내 정보",
        "en": "Your saved profile",
    },
    "expiry_month": {
        "uz": "Amal qilish muddati tugaydigan oy (hisoblangan)",
        "ru": "Месяц окончания срока (расчёт)",
        "ko": "효력 만료 월(계산값)",
        "en": "Expiry month (calculated)",
    },
    "expiry_exact": {
        "uz": "Aniq amal qilish muddati",
        "ru": "Точная дата окончания срока",
        "ko": "정확한 만료일",
        "en": "Exact expiry date",
    },
    # fraud card
    "fraud": {
        "uz": "Migratsiya agentligi tanlovda uchinchi shaxslar ishtirok etmasligini va pul "
        "soʻraganlar firibgar ekanini maʼlum qilgan. Pul bermang, quyidagi manzillarga xabar "
        "bering.",
        "ru": "Агентство миграции сообщило: третьи лица в отборе не участвуют, а те, кто "
        "просит деньги, — мошенники. Не платите и сообщите по адресам ниже.",
        "ko": "이주청은 선발에 제3자가 끼지 않으며 돈을 요구하는 사람은 사기라고 밝혔습니다. "
        "돈을 보내지 말고 아래 경로로 신고하세요.",
        "en": "The Migration Agency says that no third party takes part in the selection and "
        "that people who ask for money are fraudsters. Do not pay. Report it here.",
    },
    "fraud_report": {
        "uz": "Korrupsiyaga qarshi bot va pochta: {v}",
        "ru": "Антикоррупционный бот и почта: {v}",
        "ko": "부패 신고 봇·이메일: {v}",
        "en": "Anti-corruption bot and e-mail: {v}",
    },
    "call_centre": {
        "uz": "Agentlik aloqa markazi: {v} (dushanba–juma {hours})",
        "ru": "Колл-центр агентства: {v} (пн–пт {hours})",
        "ko": "이주청 콜센터: {v} (월~금 {hours})",
        "en": "Agency call centre: {v} (Mon–Fri {hours})",
    },
    "contacts": {
        "uz": "Agentlik manzillari: {v}",
        "ru": "Контакты агентства: {v}",
        "ko": "이주청 연락처: {v}",
        "en": "Agency contacts: {v}",
    },
    "licensed": {
        "uz": "Litsenziyali xususiy bandlik agentliklari: {v}",
        "ru": "Лицензированные частные агентства занятости: {v}",
        "ko": "허가받은 민간 고용 알선 기관 목록: {v}",
        "en": "Licensed private employment agencies: {v}",
    },
    # out_of_scope card
    "out_of_scope": {
        "uz": "Bu xizmat faqat Migratsiya agentligi eʼlonlari va roʻyxatdagi amal qilish "
        "muddati boʻyicha yordam beradi. Viza, Koreyada yashash va mehnat huquqi boʻyicha "
        "maslahat bera olmaydi.",
        "ru": "Сервис помогает только с объявлениями Агентства миграции и сроком в реестре. "
        "Консультаций по визам, пребыванию в Корее и трудовому праву он не даёт.",
        "ko": "이 서비스는 이주청 공지와 명부 효력만 안내합니다. 비자, 한국 체류, 노동법 "
        "상담은 할 수 없습니다.",
        "en": "This service only helps with Migration Agency notices and the roster. It cannot "
        "advise on visas, staying in Korea or labour law.",
    },
    "out_of_scope_next": {
        "uz": "Bu savollarni vakolatli davlat idorasiga bering. Agentlikka tegishli savollar "
        "uchun:",
        "ru": "Задайте эти вопросы уполномоченному ведомству. По вопросам к агентству:",
        "ko": "이런 문의는 담당 정부 기관에 직접 하세요. 이주청에 물어볼 일은 아래로 연락하세요.",
        "en": "Please ask the government office in charge. For questions to the agency:",
    },
    # offline card
    "offline": {
        "uz": "Yordamchi hozir javob bera olmayapti. Quyida qoidalar boʻyicha tekshirilgan "
        "joriy eʼlonlar:",
        "ru": "Помощник сейчас не может ответить. Ниже текущие объявления, проверенные по "
        "правилам:",
        "ko": "지금은 도우미가 답할 수 없습니다. 규칙으로 확인한 현재 공지는 다음과 같습니다.",
        "en": "The assistant cannot answer right now. These are the current notices, checked "
        "by fixed rules:",
    },
    "offline_empty": {
        "uz": "Yordamchi hozir javob bera olmayapti. Hozircha ochiq eʼlon topilmadi.",
        "ru": "Помощник сейчас не может ответить. Действующих объявлений не найдено.",
        "ko": "지금은 도우미가 답할 수 없습니다. 접수 중인 공지를 찾지 못했습니다.",
        "en": "The assistant cannot answer right now. No open notices were found.",
    },
    "cached": {
        "uz": "Yordamchi hozir javob bera olmayapti. Bu oldindan tayyorlangan javob: kartalardagi "
        "maʼlumotlar hozir qoidalar boʻyicha tekshirildi.",
        "ru": "Помощник сейчас не может ответить. Это заранее подготовленный ответ: данные на "
        "карточках только что проверены по правилам.",
        "ko": "지금은 도우미가 답할 수 없습니다. 미리 준비한 답변이며, 카드의 내용은 방금 규칙으로 "
        "확인했습니다.",
        "en": "The assistant cannot answer right now. This is a prepared answer; the details on "
        "the cards were checked just now by fixed rules.",
    },
    # Telegram: the confirmation button, what pressing it answers (at most 200 characters),
    # and the message after a turn was lost
    "calendar_button": {
        "uz": "📅 Taqvim faylini yuborish: {v}",
        "ru": "📅 Прислать файл календаря: {v}",
        "ko": "📅 캘린더 파일 받기: {v}",
        "en": "📅 Send the calendar file: {v}",
    },
    "calendar_sent": {
        "uz": "Taqvim fayli yuborildi.",
        "ru": "Файл календаря отправлен.",
        "ko": "캘린더 파일을 보냈습니다.",
        "en": "The calendar file was sent.",
    },
    "calendar_send_too_often": {
        "uz": "Fayl hozirgina yuborildi. Suhbatni tekshiring.",
        "ru": "Файл только что отправлен. Проверьте чат.",
        "ko": "방금 보낸 파일입니다. 대화창을 확인하세요.",
        "en": "The file was sent a moment ago. Please check the chat.",
    },
    "calendar_unavailable": {
        "uz": "Bu eʼlon uchun taqvim fayli endi mavjud emas.",
        "ru": "Для этого объявления файла календаря больше нет.",
        "ko": "이 공지는 이제 캘린더 파일을 만들 수 없습니다.",
        "en": "There is no calendar file for this notice any more.",
    },
    "write_access_required": {
        "uz": "Bot sizga yoza olmaydi. Avval /start ni yuboring, keyin tugmani qayta bosing.",
        "ru": "Бот не может вам писать. Отправьте /start и нажмите кнопку ещё раз.",
        "ko": "봇이 메시지를 보낼 수 없습니다. /start를 보낸 뒤 버튼을 다시 누르세요.",
        "en": "The bot may not write to you. Send /start, then press the button again.",
    },
    "telegram_send_failed": {
        "uz": "Faylni yuborib boʻlmadi. Birozdan keyin qayta bosing.",
        "ru": "Не удалось отправить файл. Нажмите ещё раз чуть позже.",
        "ko": "파일을 보내지 못했습니다. 잠시 뒤 다시 누르세요.",
        "en": "The file could not be sent. Please press again a little later.",
    },
    "calendar_rejected": {
        "uz": "Bu tugma sizga tegishli emas yoki eskirgan. Eʼlon haqida qayta soʻrang.",
        "ru": "Эта кнопка не ваша или устарела. Спросите об объявлении ещё раз.",
        "ko": "내 버튼이 아니거나 오래된 버튼입니다. 공지에 대해 다시 물어보세요.",
        "en": "This button is not yours or is out of date. Please ask about the notice again.",
    },
    "ask_again": {
        "uz": "Kechirasiz, oxirgi savolingizga javob yetib bormagan boʻlishi mumkin. Iltimos, uni "
        "qayta yuboring.",
        "ru": "Извините, ответ на ваш последний вопрос мог не дойти. Пожалуйста, отправьте его "
        "ещё раз.",
        "ko": "죄송합니다. 마지막 질문의 답이 전달되지 않았을 수 있습니다. 다시 보내 주세요.",
        "en": "Sorry, the answer to your last question may not have arrived. Please send it again.",
    },
    # fixed sentences instead of blocked prose
    "neutral": {
        "uz": "Tekshirilgan maʼlumotlar quyidagi kartalarda.",
        "ru": "Проверенные данные — на карточках ниже.",
        "ko": "확인된 내용은 아래 카드에 있습니다.",
        "en": "The verified details are on the cards below.",
    },
    "neutral_no_cards": {
        "uz": "Migratsiya agentligi eʼlonlari, shartlari va muddatlari haqida soʻrashingiz mumkin.",
        "ru": "Можно спросить об объявлениях Агентства миграции, их условиях и сроках.",
        "ko": "이주청 공지와 조건, 접수 일정에 대해 물어보세요.",
        "en": "You can ask about Migration Agency notices, their conditions and deadlines.",
    },
    "clarify": {
        "uz": "Tekshirish uchun quyidagilarni yozing: {fields}.",
        "ru": "Для проверки напишите: {fields}.",
        "ko": "확인하려면 다음을 알려 주세요: {fields}.",
        "en": "To check this, please tell me: {fields}.",
    },
    "clarify_open": {
        "uz": "Qaysi eʼlonni yoki qaysi maʼlumotlar boʻyicha tekshirishimni yozing.",
        "ru": "Напишите, какое объявление или какие данные проверить.",
        "ko": "어떤 공지를 확인할지, 또는 어떤 정보로 확인할지 알려 주세요.",
        "en": "Please tell me which notice or which facts I should check.",
    },
}


def text(key: str, lang: Lang, **values: object) -> str:
    return TEXT[key][lang].format(**values)


def number_bound(operator: Operator, value: int, lang: Lang) -> str:
    """``value`` as a limit: ``>=`` 80 is "at least 80", ``>`` 80 is "more than 80"."""
    return NUMBER_BOUND[operator][lang].format(v=value)


def date_bound(operator: Operator, value: dt.date, lang: Lang) -> str:
    """The same for a date, saying whether the day itself counts."""
    return DATE_BOUND[operator][lang].format(v=value.isoformat())


def neutral_text(lang: Lang, *, has_cards: bool) -> str:
    """Instead of a blocked ``commentary`` (DT-060-13·16)."""
    return text("neutral" if has_cards else "neutral_no_cards", lang)


def clarify_question(slots: Sequence[SlotName], lang: Lang) -> str:
    """The question for missing facts, made from ``asked_slots`` (DT-060-14·17)."""
    if not slots:
        return text("clarify_open", lang)
    names = [FIELD[slot][lang] for slot in dict.fromkeys(slots)]
    # A field name is written like a label. In a sentence only "EPS-TOPIK" keeps its capitals.
    plain = [n if n.startswith("EPS") else n[:1].lower() + n[1:] for n in names]
    return text("clarify", lang, fields=", ".join(plain))
