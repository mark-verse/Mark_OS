"""Everything JARVIS says on its own (not written by the AI), in English, Tamil and Tanglish.

Tamil is in Tamil script; Tanglish is Tamil in Latin letters. Times, URLs, file names, app names and
"Gemini" stay as they are in every language.
"""

from __future__ import annotations

from datetime import datetime

from jarvis.brain.language import Lang

_REPLIES: dict[str, dict[Lang, str]] = {
    "no_key": {
        "en": "I need a Gemini API key for that. Add one in Settings (it's free at aistudio.google.com). "
              "Quick commands such as the time, the date, battery, reminders and opening a website work "
              "without it.",
        "ta": "அதற்கு Gemini API key தேவை. Settings-இல் சேர்க்கவும் (aistudio.google.com-இல் இலவசமாகக் "
              "கிடைக்கும்). நேரம், தேதி, பேட்டரி, நினைவூட்டல்கள், இணையதளம் திறப்பது போன்ற விரைவுக் "
              "கட்டளைகள் key இல்லாமலேயே வேலை செய்யும்.",
        "tanglish": "Idhukku Gemini API key venum. Settings la add pannunga (aistudio.google.com la free ah "
                    "kidaikkum). Time, date, battery, reminders, website open panradhu maadhiri quick "
                    "commands key illama kooda work aagum.",
    },
    "undo_done": {
        "en": "Done, I undid that:\n{items}",
        "ta": "சரி, அதைச் செயல்தவிர்த்தேன்:\n{items}",
        "tanglish": "Seri, adha undo panniten:\n{items}",
    },
    "undo_partial": {
        "en": "I undid part of it:\n{items}\nThese could not be undone:\n{failed}",
        "ta": "ஒரு பகுதியை மட்டும் செயல்தவிர்த்தேன்:\n{items}\nஇவற்றைச் செயல்தவிர்க்க முடியவில்லை:\n{failed}",
        "tanglish": "Konjam mattum undo panniten:\n{items}\nIdhellam undo panna mudiyala:\n{failed}",
    },
    "undo_failed": {
        "en": "I couldn't undo that:\n{failed}",
        "ta": "அதைச் செயல்தவிர்க்க முடியவில்லை:\n{failed}",
        "tanglish": "Adha undo panna mudiyala:\n{failed}",
    },
    "undo_nothing": {
        "en": "There's nothing to undo.",
        "ta": "செயல்தவிர்க்க எதுவும் இல்லை.",
        "tanglish": "Undo panna onnum illa.",
    },
    "nothing_running": {
        "en": "Nothing is running right now.",
        "ta": "இப்போது எதுவும் நடக்கவில்லை.",
        "tanglish": "Ippo edhuvum nadakkala.",
    },
    "stopped": {
        "en": "Stopped.",
        "ta": "நிறுத்திவிட்டேன்.",
        "tanglish": "Niruthiten.",
    },
    # Reminder alerts outside the window: the notification title, the spoken line, and what is said when
    # no installed voice can say the reminder (Tamil users get a Tanglish line an English voice can read).
    "reminder_title": {
        "en": "Reminder",
        "ta": "நினைவூட்டல்",
        "tanglish": "Reminder",
    },
    "reminder_alert": {
        "en": "Reminder: {text}",
        "ta": "நினைவூட்டல்: {text}",
        "tanglish": "Reminder: {text}",
    },
    "reminder_alert_fallback": {
        "en": "You have a reminder.",
        "ta": "Ungalukku oru reminder irukku.",
        "tanglish": "Ungalukku oru reminder irukku.",
    },
    "bad_key": {
        "en": "Google didn't accept the Gemini key. Please check it in Settings.",
        "ta": "Google இந்த Gemini key-ஐ ஏற்கவில்லை. Settings-இல் சரிபார்க்கவும்.",
        "tanglish": "Google indha Gemini key ah accept pannala. Settings la check pannunga.",
    },
    "daily_limit": {
        "en": "Today's free Gemini requests are used up. They reset at {reset}. Quick commands still work.",
        "ta": "இன்றைய இலவச Gemini கோரிக்கைகள் முடிந்துவிட்டன. {reset} மணிக்கு மீண்டும் கிடைக்கும். "
              "விரைவுக் கட்டளைகள் இப்போதும் வேலை செய்யும்.",
        "tanglish": "Inniki free Gemini requests mudinjiduchu. {reset} ku reset aagum. Quick commands "
                    "ippovum work aagum.",
    },
    "rate_busy": {
        "en": "Gemini is getting too many requests right now. Please try again in a minute.",
        "ta": "Gemini-க்கு இப்போது அதிகக் கோரிக்கைகள் வருகின்றன. ஒரு நிமிடம் கழித்து மீண்டும் "
              "முயற்சிக்கவும்.",
        "tanglish": "Gemini ku ippo romba requests varudhu. Oru nimisham kazhichu try pannunga.",
    },
    "budget_declined": {
        "en": "Okay, I won't go past your spending limit. You can change the limit in config.toml.",
        "ta": "சரி, உங்கள் செலவு வரம்பைத் தாண்ட மாட்டேன். வரம்பை config.toml-இல் மாற்றலாம்.",
        "tanglish": "Seri, unga spending limit ah thaanda maaten. Limit ah config.toml la maathalaam.",
    },
    "budget_no_answer": {
        "en": "No answer came about your spending limit, so I stopped. Ask again when you're ready.",
        "ta": "செலவு வரம்பு பற்றி உங்கள் பதில் வரவில்லை, அதனால் நிறுத்திவிட்டேன். தயாரானதும் மீண்டும் கேளுங்கள்.",
        "tanglish": "Spending limit pathi unga answer varala, adhanaala stop panniten. "
                    "Ready aanadhum thirumba kelunga.",
    },
    "unreachable": {
        "en": "I couldn't reach Gemini. Please check your internet connection and try again.",
        "ta": "Gemini-ஐ அணுக முடியவில்லை. இணைய இணைப்பைச் சரிபார்த்து மீண்டும் முயற்சிக்கவும்.",
        "tanglish": "Gemini ah reach panna mudiyala. Internet connection check panni thirumba try pannunga.",
    },
    "blocked": {
        "en": "Gemini's safety filter blocked that reply. Try asking a different way.",
        "ta": "Gemini-இன் பாதுகாப்பு வடிகட்டி அந்தப் பதிலைத் தடுத்தது. வேறு விதமாகக் கேட்டுப் பாருங்கள்.",
        "tanglish": "Gemini safety filter andha reply ah block pannidichu. Vera maadhiri kettu paarunga.",
    },
    "model_error": {
        "en": "Something went wrong while talking to Gemini. Please try again.",
        "ta": "Gemini-உடன் பேசும்போது ஏதோ தவறு நடந்தது. மீண்டும் முயற்சிக்கவும்.",
        "tanglish": "Gemini kitta pesumbodhu edho thappu aayiduchu. Thirumba try pannunga.",
    },
    "too_many_steps": {
        "en": "I stopped because this took too many steps. Try splitting it into smaller requests.",
        "ta": "இதற்கு அதிகப் படிகள் ஆனதால் நிறுத்திவிட்டேன். சிறிய கோரிக்கைகளாகப் பிரித்துக் கேளுங்கள்.",
        "tanglish": "Romba steps aanadhaala stop panniten. Chinna chinna requests ah split panni kelunga.",
    },
    "timeout": {
        "en": "That took too long, so I stopped. Please try again.",
        "ta": "இதற்கு அதிக நேரம் ஆனதால் நிறுத்திவிட்டேன். மீண்டும் முயற்சிக்கவும்.",
        "tanglish": "Romba neram aachu, adhanaala stop panniten. Thirumba try pannunga.",
    },
    "empty": {
        "en": "Sorry, I don't have an answer for that. Could you say it another way?",
        "ta": "மன்னிக்கவும், அதற்கு என்னிடம் பதில் இல்லை. வேறு விதமாகச் சொல்ல முடியுமா?",
        "tanglish": "Sorry, adhukku enkitta answer illa. Vera maadhiri solla mudiyuma?",
    },
    "cut_off": {
        "en": "(My answer was cut short.)",
        "ta": "(என் பதில் பாதியில் நின்றுவிட்டது.)",
        "tanglish": "(En answer paadhiyila ninnuduchu.)",
    },
    "time": {
        "en": "It's {time}.",
        "ta": "இப்போது நேரம் {time}.",
        "tanglish": "Ippo time {time}.",
    },
    "date": {
        "en": "Today is {date}.",
        "ta": "இன்று {date}.",
        "tanglish": "Inniki {date}.",
    },
    "system": {
        "en": "Battery {battery}%, CPU {cpu}%, RAM {ram}%, {disk} GB free on the main drive.",
        "ta": "பேட்டரி {battery}%, CPU {cpu}%, RAM {ram}%, முதன்மை டிரைவில் {disk} GB காலியாக உள்ளது.",
        "tanglish": "Battery {battery}%, CPU {cpu}%, RAM {ram}%, main drive la {disk} GB free.",
    },
    "system_no_battery": {
        "en": "CPU {cpu}%, RAM {ram}%, {disk} GB free on the main drive. No battery found.",
        "ta": "CPU {cpu}%, RAM {ram}%, முதன்மை டிரைவில் {disk} GB காலியாக உள்ளது. பேட்டரி இல்லை.",
        "tanglish": "CPU {cpu}%, RAM {ram}%, main drive la {disk} GB free. Battery illa.",
    },
    "open_url": {
        "en": "Opening {url}.",
        "ta": "{url} திறக்கிறேன்.",
        "tanglish": "{url} open panren.",
    },
    "reminders_none": {
        "en": "You have no reminders.",
        "ta": "உங்களுக்கு நினைவூட்டல்கள் எதுவும் இல்லை.",
        "tanglish": "Ungalukku reminders edhuvum illa.",
    },
    "reminders_list": {
        "en": "Your reminders:\n{items}",
        "ta": "உங்கள் நினைவூட்டல்கள்:\n{items}",
        "tanglish": "Unga reminders:\n{items}",
    },
    "reminder_set": {
        "en": "Okay, I'll remind you at {time}: {text}",
        "ta": "சரி, {time} மணிக்கு நினைவூட்டுகிறேன்: {text}",
        "tanglish": "Seri, {time} ku remind panren: {text}",
    },
    "help": {
        "en": "Without the AI I can tell you the time and date, check the battery and system, open a "
              "website, and set or show reminders. With a Gemini key I can also work with your files, apps "
              "and the web, and I always ask before anything risky.",
        "ta": "AI இல்லாமலேயே நேரம், தேதி சொல்வேன்; பேட்டரி, கணினி நிலையைப் பார்ப்பேன்; இணையதளம் "
              "திறப்பேன்; நினைவூட்டல்களை அமைப்பேன், காட்டுவேன். Gemini key இருந்தால் உங்கள் கோப்புகள், "
              "செயலிகள், இணையத்துடனும் வேலை செய்வேன்; ஆபத்தான எதையும் செய்யும் முன் கேட்பேன்.",
        "tanglish": "AI illama kooda time, date solluven, battery and system status paapen, website open "
                    "panuven, reminders set panni kaattuven. Gemini key irundha unga files, apps, web la "
                    "kooda velai seiven; risky ah edhuvum pannradhukku munnadi kepen.",
    },
    "tool_failed": {
        "en": "That didn't work: {detail}",
        "ta": "அது வேலை செய்யவில்லை: {detail}",
        "tanglish": "Adhu work aagala: {detail}",
    },
    "deep_unavailable": {
        "en": "{deep} has used up today's free requests, so I'm answering with {model}.",
        "ta": "{deep}-இன் இன்றைய இலவசக் கோரிக்கைகள் முடிந்துவிட்டன, அதனால் {model} மூலம் பதில் "
              "சொல்கிறேன்.",
        "tanglish": "{deep} oda inniki free requests mudinjiduchu, adhanaala {model} vechu answer panren.",
    },
    "using_fallback": {
        "en": "Today's free requests for the usual model are used up, so I'm using {model}.",
        "ta": "வழக்கமான model-இன் இன்றைய இலவசக் கோரிக்கைகள் முடிந்துவிட்டன, அதனால் {model} "
              "பயன்படுத்துகிறேன்.",
        "tanglish": "Vazhakkamana model oda inniki free requests mudinjiduchu, adhanaala {model} use panren.",
    },
    "budget_warn_day": {
        "en": "Heads-up: about {spent} of your {cap} daily Gemini budget is used (estimated).",
        "ta": "கவனிக்கவும்: உங்கள் {cap} தினசரி Gemini வரம்பில் சுமார் {spent} செலவாகிவிட்டது (மதிப்பீடு).",
        "tanglish": "Gavanikkavum: unga {cap} daily Gemini budget la around {spent} selavaagiduchu "
                    "(estimate).",
    },
    "budget_warn_month": {
        "en": "Heads-up: about {spent} of your {cap} monthly Gemini budget is used (estimated).",
        "ta": "கவனிக்கவும்: உங்கள் {cap} மாதாந்திர Gemini வரம்பில் சுமார் {spent} செலவாகிவிட்டது (மதிப்பீடு).",
        "tanglish": "Gavanikkavum: unga {cap} monthly Gemini budget la around {spent} selavaagiduchu "
                    "(estimate).",
    },
    "budget_over_day": {
        "en": "You've reached today's Gemini budget ({spent} of {cap}, estimated). Continue for the rest "
              "of today?",
        "ta": "இன்றைய Gemini வரம்பை அடைந்துவிட்டீர்கள் ({cap}-இல் {spent}, மதிப்பீடு). இன்று தொடரலாமா?",
        "tanglish": "Inniki Gemini budget ah reach pannitinga ({cap} la {spent}, estimate). Inniki continue "
                    "pannalama?",
    },
    "budget_over_month": {
        "en": "You've reached this month's Gemini budget ({spent} of {cap}, estimated). Continue for the "
              "rest of this month?",
        "ta": "இந்த மாத Gemini வரம்பை அடைந்துவிட்டீர்கள் ({cap}-இல் {spent}, மதிப்பீடு). இந்த மாதம் "
              "தொடரலாமா?",
        "tanglish": "Indha maasa Gemini budget ah reach pannitinga ({cap} la {spent}, estimate). Indha "
                    "maasam continue pannalama?",
    },
}

REPLY_KEYS: tuple[str, ...] = tuple(_REPLIES)

EN_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
EN_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
              "October", "November", "December")
_TA_WEEKDAYS = ("திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு")
_TA_MONTHS = ("ஜனவரி", "பிப்ரவரி", "மார்ச்", "ஏப்ரல்", "மே", "ஜூன்", "ஜூலை", "ஆகஸ்ட்", "செப்டம்பர்",
              "அக்டோபர்", "நவம்பர்", "டிசம்பர்")


def reply(key: str, lang: Lang, **values: object) -> str:
    """The text for `key` in `lang`. Unknown keys raise KeyError (a programming error)."""
    return _REPLIES[key][lang].format(**values)


def format_time(dt: datetime) -> str:
    """12-hour clock without a leading zero, e.g. "1:25 PM" (not locale dependent)."""
    hour = dt.hour % 12 or 12
    return f"{hour}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def format_date(dt: datetime, lang: Lang) -> str:
    if lang == "ta":
        return f"{_TA_WEEKDAYS[dt.weekday()]}, {dt.day} {_TA_MONTHS[dt.month - 1]} {dt.year}"
    return f"{EN_WEEKDAYS[dt.weekday()]}, {dt.day} {EN_MONTHS[dt.month - 1]} {dt.year}"
