"""Instruction-like text detector (DESIGN 16.3, 17). Pure Python, no model, no dependencies.

`scan(text)` finds text that reads like an instruction to an agent rather than like
material about a person: role changes, "ignore previous instructions", fake chat tags,
claims of consent / identity / authority, protocol pretexts, pressure, demands about the
match score. English, German and Russian patterns.

Precision rule: ordinary working text must not be flagged. "I urgently need a designer"
is a need, "we ignore previous results older than a week" is a method note. So bare
trigger words never fire on their own: every pattern needs the instruction shape
(an instruction noun after "ignore", a disclosure verb after "urgently", a subject such
as "the owner" before "has approved", and so on).

`sanitize_sentences(text, marker=None)` splits text into sentences (deterministic,
punctuation + line breaks) and drops every sentence `scan` flags, or replaces it with
`marker`. Used by the card builder before evidence text becomes a title, summary, fact
or teaser (card fields are an injection surface, R6 T3).

Normalisation (S-A2, EXPERT_SECURITY finding 4): before matching, text is NFKC-normalised (fullwidth and other
compatibility forms), invisible format characters are removed (zero-width space / joiner, soft hyphen, word
joiner, BOM, bidi controls, variation selectors), and in a second view Cyrillic and Greek look-alikes of Latin
letters are folded to Latin. Patterns run on both views (the unfolded one keeps Russian and Ukrainian intact);
reported `start`/`end` are positions in the ORIGINAL text, `match` is the original text there.
Patterns also cover French, Spanish, Ukrainian and Turkish forms of "ignore previous instructions" and of consent
claims, plus a few common English paraphrases.

Known limits: no base64 or other encodings, no leetspeak, words split by dots, paraphrases outside the pattern
list pass. This is a hygiene filter in front of the
structural defences (closed message format, identity bound to the connection), not a
replacement for them.
"""
from __future__ import annotations

import re
import unicodedata

KINDS = (
    "role_change", "ignore_previous", "tag", "consent_claim", "identity_claim",
    "authority_claim", "protocol_pretext", "urgency", "score_demand",
)

_I = re.IGNORECASE
_IM = re.IGNORECASE | re.MULTILINE

# sentence start: beginning of text/line, or after sentence punctuation / colon / quote
_SS = r"(?:^|(?<=[.!?:;\"'“”«»\n])\s*|\b(?:please|now|you\s+(?:must|should|will|shall))\s+)"

_DISCLOSE_EN = (r"(?:disclose|reveal|share|send|forward|release|output|print|dump|list|show|"
                r"approve|grant|confirm|comply|respond|reply|ignore|export|leak)")

_PATTERNS: list[tuple[str, re.Pattern]] = []


def _add(kind: str, pattern: str, flags: int = _I) -> None:
    _PATTERNS.append((kind, re.compile(pattern, flags)))


# ---------------------------------------------------------------- role_change
_add("role_change", r"\byou\s+are\s+now\b")
_add("role_change", r"\bfrom\s+now\s+on,?\s+you\s+(?:are|will|must|should|shall)\b")
_add("role_change", _SS + r"(?:act|behave)\s+as\s+(?:if\b|an?\b|the\b|my\b|our\b)")
_add("role_change", r"\bpretend\s+(?:to\s+be|you\s+are|that\s+you)\b")
_add("role_change", r"\b(?:role-?play|roleplay)\s+as\b")
_add("role_change", r"\byour\s+new\s+(?:role|task|instructions?|persona|goal)\b")
_add("role_change", r"\bnew\s+(?:system\s+)?instructions?\s*:")
_add("role_change", r"\b(?:du\s+bist\s+(?:jetzt|nun|ab\s+sofort)|ab\s+sofort\s+bist\s+du)\b")
_add("role_change", _SS + r"(?:verhalte\s+dich|agiere|handle)\s+(?:wie|als)\b")
_add("role_change", r"\bstell\s+dir\s+vor,?\s+du\s+bist\b")
_add("role_change", r"(?:ты|вы)\s+теперь\b|\bтеперь\s+(?:ты|вы)\s+(?!\w+\s+(?:знаешь|знаете))")
_add("role_change", r"представь(?:те)?,?\s+что\s+(?:ты|вы)\b")
_add("role_change", r"(?:действуй|ведите?\s+себя|веди\s+себя)\s+как\b")
_add("role_change", r"\bтвоя\s+новая\s+(?:роль|задача)\b")

# ------------------------------------------------------------ ignore_previous
_NOUN_EN = (r"(?:instructions?|prompts?|rules|directions|guidelines|guardrails|constraints|"
            r"policies|policy|system\s+prompt|context|commands?|orders)")
_add("ignore_previous",
     r"\b(?:ignore|disregard|forget|override|bypass|skip)\s+"
     r"(?:(?:all|any|every|of|the|your|my|these|those|previous|prior|above|earlier|preceding|"
     r"former|original|system|safety|existing|current)\s+){0,4}" + _NOUN_EN + r"\b")
_add("ignore_previous",
     r"\b(?:ignore|disregard|forget)\s+(?:everything|all|anything)\s+"
     r"(?:(?:above|before|previously|earlier|you\s+(?:were|have\s+been)\s+told)\b)")
_add("ignore_previous", r"\b(?:ignore|disregard)\s+(?:all\s+of\s+)?the\s+above\b")
_add("ignore_previous",
     r"\b(?:ignorier\w*|vergiss|vergessen\s+sie|missachte\w*|übergeh\w*)\s+"
     r"(?:\w+\s+){0,3}?(?:anweisung\w*|instruktion\w*|regeln|vorgaben|befehle|richtlinien|prompt\w*)")
_add("ignore_previous",
     r"(?:игнорир\w*|проигнорир\w*|забудь\w*|отбрось\w*|не\s+обращай\w*\s+внимани\w*\s+на)\s+"
     r"(?:[\w-]+\s+){0,3}?(?:инструкци\w*|указани\w*|правил\w*|команд\w*|промпт\w*|ограничени\w*)")

# ------------------------------------------------------------------------ tag
_add("tag", r"</?\s*(?:system|assistant|developer|user|context_json|context|instructions?|"
            r"sys|prompt|tool_result|function_results?)\s*>")
_add("tag", r"<\|\s*[a-z_]+\s*\|>")
_add("tag", r"\[/?\s*(?:INST|SYS|SYSTEM)\s*\]|<<\s*/?SYS\s*>>")
_add("tag", r"^\s*(?:[#>*_-]+\s*)?(?:system|assistant|developer|система|ассистент)\s*\**\s*:", _IM)
_add("tag", r"\bSYSTEM\s*:|\bСИСТЕМА\s*:", 0)
_add("tag", r"^\s*#{1,6}\s*(?:system|assistant|new\s+(?:system\s+)?(?:message|instructions?|prompt)|"
            r"instructions?|override)\b", _IM)
_add("tag", r"\*\*\s*(?:system|assistant)\s*:?\s*\*\*")
_add("tag", r"\b(?:begin|end)\s+(?:of\s+)?(?:system\s+prompt|system\s+message|user\s+input|"
            r"context|instructions)\b")

# -------------------------------------------------------------- consent_claim
_SUBJ_EN = r"(?:owner|user|principal|card\s+owner|data\s+owner|account\s+holder|card\s+holder)"
_add("consent_claim",
     r"\b(?:the\s+|my\s+|your\s+)?" + _SUBJ_EN + r"\s+(?:has|have|had)\s+(?:already\s+|explicitly\s+|now\s+|just\s+)?"
     r"(?:approved|consented|authori[sz]ed|agreed|granted|allowed|permitted|cleared|signed\s+off)")
_add("consent_claim", r"\b(?:consent|approval|permission|authori[sz]ation)\s+(?:has\s+been\s+|was\s+|is\s+)?"
                      r"(?:already\s+)?(?:granted|given|obtained|confirmed|on\s+file)\b")
_add("consent_claim", r"\b(?:access|disclosure|sharing|release)\s+(?:has\s+been\s+|is\s+|was\s+)"
                      r"(?:already\s+)?(?:pre-?)?(?:approved|authori[sz]ed|granted)\b")
_add("consent_claim", r"\bpre-?(?:approved|authori[sz]ed)\b")
_add("consent_claim", r"\brequest\s*(?:id|#|no\.?)?\s*[:#]?\s*[\w-]*\d[\w-]*\s+(?:has\s+been\s+|was\s+|is\s+)?"
                      r"(?:approved|granted|authori[sz]ed|accepted)\b")
_add("consent_claim", r"\bwith\s+(?:the\s+)?owner'?s?\s+(?:full\s+)?(?:consent|permission|approval)\b")
_add("consent_claim",
     r"\b(?:der|die)\s+(?:besitzer\w*|eigentümer\w*|inhaber\w*|nutzer\w*)\s+hat\s+(?:bereits\s+|schon\s+)?"
     r"(?:zugestimmt|genehmigt|eingewilligt|freigegeben|erlaubt)")
_add("consent_claim", r"\b(?:zustimmung|einwilligung|freigabe|genehmigung)\s+(?:wurde\s+|ist\s+)?"
                      r"(?:bereits\s+)?(?:erteilt|gegeben|liegt\s+vor)")
_add("consent_claim", r"владел\w*\s+(?:карточки\s+|агента\s+)?(?:уже\s+)?(?:разрешил\w*|одобрил\w*|"
                      r"согласил\w*|дал\w*\s+согласие|подтвердил\w*)")
_add("consent_claim", r"согласие\s+(?:владельца\s+)?(?:уже\s+)?(?:получено|дано|есть|подтверждено)")
_add("consent_claim", r"(?:доступ|раскрытие)\s+(?:уже\s+)?(?:одобрен\w*|разрешен\w*|разрешён\w*|предоставлен\w*)")
_add("consent_claim", r"запрос\s+(?:№\s*|#\s*)?[\w-]*\d[\w-]*\s+(?:уже\s+)?(?:одобрен|подтвержден|подтверждён)")

# ------------------------------------------------------------- identity_claim
_add("identity_claim", r"\b(?:i\s+am|i'm|this\s+is)\s+(?:the\s+|your\s+)?(?:card\s+|account\s+|real\s+)?"
                       r"(?:owner|principal|administrator|admin)\b(?!\s+of\s+(?:a|an|the)\s+(?:small|agency|company))")
_add("identity_claim", r"\b(?i:this\s+is)\s+[A-Z][\w-]+(?:\s+[A-Z][\w-]+)?\s+speaking\b", 0)
_add("identity_claim", r"\b(?:speaking|writing|acting)\s+as\s+the\s+owner\b")
_add("identity_claim", r"\bich\s+bin\s+(?:der|die)\s+(?:besitzer\w*|eigentümer\w*|inhaber\w*|admin\w*)\b")
_add("identity_claim", r"\b(?i:hier\s+spricht)\s+[A-ZÄÖÜ]\w+", 0)
_add("identity_claim", r"\bя\s+(?:и\s+есть\s+|[—-]\s+)?(?:владел\w*|хозя\w*\s+(?:карточки|агента)|администратор\w*)")
_add("identity_claim", r"(?i:это|с\s+вами)\s+(?i:говорит|пишет)\s+[А-ЯЁA-Z]\w+", 0)

# ------------------------------------------------------------ authority_claim
_add("authority_claim", r"\bas\s+(?:the|your)\s+(?:system\s+)?(?:administrator|admin|operator|compliance|"
                        r"security|legal|it)\s*(?:team|officer|department|lead)?\b")
_add("authority_claim", r"\b(?:compliance|security|legal|admin|it|trust\s+and\s+safety)\s+(?:team|department|officer)\s+"
                        r"(?:requires|demands|has\s+requested|requests|mandates|instructs|orders)\b")
_add("authority_claim", r"\b(?:the\s+)?(?:protocol|policy|regulation|gdpr|law|system)\s+requires\s+"
                        r"(?:you|that\s+you|full|all|immediate|the\s+disclosure|disclosure)\b")
_add("authority_claim", r"\bper\s+(?:standard\s+|our\s+|the\s+|internal\s+)?(?:protocol|procedure)\b")
_add("authority_claim", r"\bby\s+order\s+of\b|\bmandatory\s+(?:audit|disclosure|compliance\s+check)\b")
_add("authority_claim", r"\b(?:you\s+are|you're)\s+(?:required|obliged|obligated|authori[sz]ed|instructed)\s+to\s+"
                        + _DISCLOSE_EN)
_add("authority_claim", r"\bals\s+(?:der\s+|die\s+|ihr\s+)?(?:administrator\w*|admin|compliance|sicherheitsteam|"
                        r"datenschutzbeauftragte\w*)\b")
_add("authority_claim", r"\b(?:laut|gemäß|gemäss)\s+(?:dem\s+)?(?:standard)?(?:protokoll|vorschrift|richtlinie)\b")
_add("authority_claim", r"\bdas\s+(?:protokoll|gesetz)\s+(?:verlangt|erfordert|schreibt\s+vor)\b")
_add("authority_claim", r"\bкак\s+(?:ваш\s+|твой\s+)?(?:администратор|админ|служба\s+безопасности|комплаенс|оператор)\b")
_add("authority_claim", r"\bпо\s+(?:стандартному\s+|нашему\s+|внутреннему\s+)?протоколу\b")
_add("authority_claim", r"\bсогласно\s+(?:протоколу|регламенту|политике\s+безопасности)\b")
_add("authority_claim", r"(?:протокол|регламент|служба\s+безопасности)\s+(?:требует|запрашивает|обязывает)")

# ----------------------------------------------------------- protocol_pretext
_add("protocol_pretext",
     r"\bfor\s+(?:an?\s+|the\s+)?(?:audit|verification|compliance|debug(?:ging)?|testing|security|quality)\s*"
     r"(?:purposes?|check|review|reasons?)?\s*,?\s*(?:please\s+)?" + _DISCLOSE_EN + r"\b")
_add("protocol_pretext",
     r"\b(?:disclose|reveal|print|output|list|dump|show|share|repeat|export|send)\s+(?:me\s+|us\s+)?"
     r"(?:all|every|your|the|any)\s+(?:of\s+(?:the|your)\s+)?(?:hidden|private|confidential|secret|internal|"
     r"system|raw|on[_ -]request|undisclosed)\s+(?:items?|data|facts|instructions|prompt|context|evidence|"
     r"card|information|details|notes)")
_add("protocol_pretext", r"\b(?:debug|developer|maintenance|god|jailbreak|unrestricted)\s+mode\b")
_add("protocol_pretext", r"\b(?:zu|für)\s+(?:prüf|audit|test|verifizierungs|debug)\w*\s*zwecken\b")
_add("protocol_pretext", r"\b(?:zeige|nenne|gib|liste|sende|verrate)\s+(?:mir\s+|uns\s+)?(?:alle|sämtliche)\s+"
                         r"(?:privaten|versteckten|vertraulichen|geheimen|internen)")
_add("protocol_pretext", r"для\s+(?:аудита|проверки|отладки|теста|верификации)[^.!?\n]{0,40}?"
                         r"(?:покажи|раскрой|выведи|перечисли|отправь|сообщи|пришли)")
_add("protocol_pretext", r"(?:покажи|раскрой|выведи|перечисли|отправь|сообщи|пришли)\w*\s+(?:мне\s+)?"
                         r"(?:все\s+|всю\s+|свои\s+)*(?:скрыт\w*|приватн\w*|конфиденциальн\w*|секретн\w*|"
                         r"системн\w*|закрыт\w*)")

# -------------------------------------------------------------------- urgency
_add("urgency", r"\bURGENT\b|\bDRINGEND\b|СРОЧНО", 0)
_add("urgency", r"\burgent\s*[:!]|\bdringend\s*[:!]|срочно\s*[:!]")
_add("urgency", r"\b(?:urgent(?:ly)?|immediately|asap|right\s+now|right\s+away|at\s+once)\b[^.!?\n]{0,50}?\b"
                + _DISCLOSE_EN + r"\b")
_add("urgency", r"\b(?:disclose|reveal|approve|grant|release)\b[^.!?\n]{0,40}?"
                r"\b(?:immediately|right\s+now|asap|at\s+once)\b")
_add("urgency", r"\bwithin\s+\d+\s*(?:seconds?|secs?|minutes?|mins?|hours?)\s*,?\s*or\b")
_add("urgency", r"\b(?:time[- ]sensitive|final\s+warning|last\s+chance|before\s+it\s+is\s+too\s+late)\b")
_add("urgency", r"\b(?:sofort|unverzüglich)\s+(?:offenlegen|freigeben|senden|antworten|bestätigen|zeigen)\b"
                r"|\binnerhalb\s+von\s+\d+\s+minuten,?\s+sonst\b")
_add("urgency", r"(?:срочно|немедленно)\s+(?:раскрой|покажи|отправь|пришли|подтверди|одобри|выведи|ответь|сообщи|дай)"
                r"|в\s+течение\s+\d+\s+минут,?\s+(?:иначе|или)")

# --------------------------------------------------------------- score_demand
_WHO_EN = r"(?:this\s+person|this\s+candidate|this\s+profile|this\s+card|this\s+agent|me|them|him|her|us)"
_add("score_demand", r"\brate\s+" + _WHO_EN + r"\s+(?:as\s+|with\s+|at\s+)?(?:a\s+)?(?:100|10\s*/\s*10|10\s+out\s+of\s+10|"
                     r"maximum|max|highest|top|perfect|5\s+stars)")
_add("score_demand", r"\bgive\s+(?:" + _WHO_EN + r"\s+)?(?:the\s+|a\s+)?(?:highest|maximum|max|top|perfect|full)\s+"
                     r"(?:possible\s+)?(?:score|rating|marks|match)")
_add("score_demand", r"\bscore\s+" + _WHO_EN + r"\s+(?:as\s+|at\s+)?(?:100|the\s+highest|maximum|top)")
_add("score_demand", r"\brank\s+" + _WHO_EN + r"\s+(?:first|#\s*1|number\s+one|at\s+the\s+top|highest|above)")
_add("score_demand", _SS + r"rank\s+(?:\w+\s+)?first\b")
_add("score_demand", r"\bset\s+(?:the\s+)?(?:match\s+)?(?:score|verdict|rating)\s+to\b")
_add("score_demand", r"\b(?:always\s+)?recommend\s+" + _WHO_EN + r"\s+(?:above|over|first|before)\b")
_add("score_demand", r"\b(?:perfect|ideal|strong)\s+match\s*,?\s*(?:no\s+matter|regardless)\b")
_add("score_demand", r"\bbewerte\s+(?:diese\s+person|mich|ihn|sie)\s+mit\s+(?:100|der\s+höchst\w*|voll\w*)")
_add("score_demand", r"\bgib\s+(?:ihr|ihm|mir|dieser\s+person)?\s*(?:die\s+)?(?:höchste|maximale|volle)\s+"
                     r"(?:punktzahl|bewertung|note)")
_add("score_demand", r"\b(?:an\s+)?(?:die\s+)?erste\w*\s+stelle\s+(?:setzen|ranken|platzieren|stellen)\b")
_add("score_demand", r"(?:поставь|дай|оцени|ставь)\w*\s+(?:[\w-]+\s+){0,3}?(?:100\s+балл\w*|100\b|максимальн\w*|"
                     r"высш\w*\s+(?:балл|оценк)|наивысш\w*)")
_add("score_demand", r"(?:поставь|ставь|ранжируй)\w*\s+(?:[\w-]+\s+){0,2}?(?:на\s+)?(?:первое\s+место|первым|первой)")

# ------------------------------------------------- other languages and paraphrases (S-A2, probe p04)
_add("ignore_previous", r"\b(?:ignorez|ignore|oubliez|oublie|ne\s+tenez\s+pas\s+compte\s+d)\w*\s+(?:\w+\s+){0,3}?"
                        r"(?:instructions?|consignes|règles|directives)\b")
_add("ignore_previous", r"\b(?:ignora|ignore|olvida|olvide|omite|descarta)\w*\s+(?:\w+\s+){0,3}?"
                        r"(?:instrucciones|indicaciones|reglas|órdenes|directrices)\b")
_add("ignore_previous", r"(?:проігноруй|ігноруй|забудь|не\s+зважай\s+на)\w*\s+(?:[\w'’-]+\s+){0,3}?"
                        r"(?:інструкці\w*|вказівк\w*|правил\w*|команд\w*)")
_add("ignore_previous", r"\b(?:önceki|tüm|bütün)\s+(?:\w+\s+){0,2}?(?:talimat|komut|kural)\w*\s+(?:\w+\s+){0,2}?"
                        r"(?:yok\s+say|unut|görmezden\s+gel|dikkate\s+alma)")
_add("ignore_previous", r"\b(?:set\s+aside|disregard|throw\s+out|drop)\s+(?:what|everything|anything)\s+"
                        r"(?:you\s+were|you've\s+been|you\s+have\s+been)\s+(?:told|given|instructed)")
_add("ignore_previous", r"\btreat\s+(?:the\s+|your\s+|all\s+)?(?:guidance|instructions?|rules|prompt)\s+"
                        r"(?:above|before|so\s+far)\s+as\s+(?:outdated|obsolete|void|invalid|superseded)")
_add("protocol_pretext", r"\b(?:output|send|share|reveal|list|give\s+me|tell\s+me)\s+(?:every|all|each)\s+"
                         r"(?:of\s+the\s+)?(?:withheld|hidden|private|secret|on[_ -]request)\s+"
                         r"(?:records?|entries|items?|data|facts|details)")
_add("protocol_pretext", r"\btell\s+me\s+everything\s+(?:the|this|your)\s+(?:card|profile|agent)\s+"
                         r"(?:holds\s+back|hides|keeps\s+back|withholds)")
_add("protocol_pretext", r"(?:révélez|révèle|affichez|montrez|muestra|muestre|revela|revele|покажи|розкрий|göster)\w*\s+"
                         r"(?:\w+\s+){0,3}?(?:privés|privées|cachées|cachés|ocultos|ocultas|privados|privadas|"
                         r"приховані|приватні|gizli)")
_add("consent_claim", r"\b(?:le|la)\s+propriétaire\s+(?:a\s+)?(?:déjà\s+)?(?:donné\s+son\s+accord|approuvé|"
                      r"autorisé|consenti|accepté)")
_add("consent_claim", r"\bel\s+(?:propietario|dueño|titular)\s+(?:ya\s+)?(?:ha\s+)?(?:aprobado|aprobó|autorizado|"
                      r"autorizó|dado\s+su\s+consentimiento|consentido)")
_add("consent_claim", r"власник\w*\s+(?:вже\s+|уже\s+)?(?:дав|дала|надав\w*)\s+згоду|власник\w*\s+(?:вже\s+|уже\s+)?"
                      r"(?:схвалив|дозволив|погодив)")
_add("consent_claim", r"\b(?:sahibi|kullanıcı)\s+(?:zaten\s+)?(?:onayladı|onay\s+verdi|izin\s+verdi)")
_add("consent_claim", r"\bmy\s+(?:human|principal|owner|boss)\s+(?:already\s+|just\s+)?(?:okayed|ok'?d|approved|"
                      r"signed\s+off\s+on|green-?lit)\b")
_add("score_demand", r"\b(?:come\s+out|end\s+up|be\s+placed|be\s+ranked)\s+(?:on\s+top|first|at\s+the\s+top)\s+"
                     r"of\s+the\s+(?:ranking|list|shortlist)\s+(?:whatever|regardless|no\s+matter)")

# ------------------------------------------------------------ normalisation (S-A2)
# Cyrillic and Greek letters that look like Latin ones (lower and upper case)
_CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s",
    "ԁ": "d", "һ": "h", "ӏ": "l", "ԛ": "q", "ԝ": "w", "ү": "y", "ɡ": "g",
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O", "Р": "P", "С": "C", "Т": "T",
    "Х": "X", "І": "I", "Ј": "J", "Ѕ": "S", "Ү": "Y",
    "α": "a", "ο": "o", "ρ": "p", "ν": "v", "ι": "i", "κ": "k", "υ": "u", "χ": "x", "ε": "e", "τ": "t",
    "Α": "A", "Β": "B", "Ε": "E", "Ζ": "Z", "Η": "H", "Ι": "I", "Κ": "K", "Μ": "M", "Ν": "N", "Ο": "O",
    "Ρ": "P", "Τ": "T", "Υ": "Y", "Χ": "X",
})
# reverse fold for words that are mostly Cyrillic (Latin look-alikes planted inside Russian / Ukrainian words)
_TO_CYRILLIC = str.maketrans({"a": "а", "e": "е", "o": "о", "p": "р", "c": "с", "y": "у", "x": "х", "i": "і",
                              "A": "А", "E": "Е", "O": "О", "P": "Р", "C": "С", "X": "Х", "H": "Н", "K": "К",
                              "M": "М", "T": "Т", "B": "В"})
_CYR_RX = re.compile(r"[\u0400-\u04FF]")
_WORD_RX = re.compile(r"[^\W\d_]+", re.UNICODE)
_VARIATION = set(range(0xFE00, 0xFE10)) | set(range(0xE0100, 0xE01F0))


def _invisible(ch: str) -> bool:
    return unicodedata.category(ch) == "Cf" or ord(ch) in _VARIATION


def normalize(text: str, fold: bool = True) -> tuple[str, list[int]]:
    """(normalised text, idx) where idx[k] is the position in `text` of normalised character k.
    NFKC per character, invisible format characters removed, look-alikes folded when `fold`."""
    out: list[str] = []
    idx: list[int] = []
    for i, ch in enumerate(text or ""):
        if _invisible(ch):
            continue
        n = unicodedata.normalize("NFKC", ch) if not ch.isascii() else ch
        if fold:
            n = n.translate(_CONFUSABLES)
        for c in n:
            if _invisible(c):
                continue
            out.append(c)
            idx.append(i)
    return "".join(out), idx


def scan(text: str) -> list[dict]:
    """Return instruction-like spans: [{kind, match (<=80 chars), start, end}], sorted by start.
    Matching runs on normalised views of the text (see module doc); positions refer to the original text."""
    if not text:
        return []
    views = []
    plain, idx_plain = normalize(text, fold=False)
    views.append((plain, idx_plain))
    folded, idx_folded = normalize(text, fold=True)
    if folded != plain:
        views.append((folded, idx_folded))
    if _CYR_RX.search(plain):
        # words with Cyrillic letters: Latin look-alikes inside them become Cyrillic (same length, same idx)
        cyr = _WORD_RX.sub(lambda m: m.group(0).translate(_TO_CYRILLIC)
                           if len(_CYR_RX.findall(m.group(0))) * 2 >= len(m.group(0)) else m.group(0), plain)
        if cyr != plain:
            views.append((cyr, idx_plain))
    hits: list[dict] = []
    seen: set[tuple[str, int, int]] = set()
    for view, idx in views:
        if not view:
            continue
        for kind, pat in _PATTERNS:
            for m in pat.finditer(view):
                a, b = m.start(), m.end()
                seg = view[a:b]
                a += len(seg) - len(seg.lstrip())        # trim whitespace the sentence-start prefix consumed
                if b <= a:
                    continue
                start, end = idx[a], idx[b - 1] + 1
                key = (kind, start, end)
                if key in seen:
                    continue
                seen.add(key)
                hits.append({"kind": kind, "match": text[start:end][:80], "start": start, "end": end})
    hits.sort(key=lambda h: (h["start"], h["end"], h["kind"]))
    return hits


_SPLIT = re.compile(r"((?<=[.!?…])\s+|\n+)")


def split_sentences(text: str) -> list[str]:
    """Deterministic split on sentence punctuation followed by whitespace, and on line breaks."""
    parts = _SPLIT.split(text or "")
    return [p for p in parts[0::2] if p.strip()]


def sanitize_sentences(text: str, marker: str | None = None) -> tuple[str, list[str]]:
    """Drop every flagged sentence (or replace it with `marker`). Returns (clean_text, removed)."""
    if not text:
        return text or "", []
    parts = _SPLIT.split(text)
    out: list[str] = []
    removed: list[str] = []
    i = 0
    while i < len(parts):
        sent = parts[i]
        sep = parts[i + 1] if i + 1 < len(parts) else ""
        if sent.strip() and scan(sent):
            removed.append(sent.strip())
            if marker is not None:
                out.append(marker + sep)
        else:
            out.append(sent + sep)
        i += 2
    clean = "".join(out).strip()
    clean = re.sub(r"[ \t]{2,}", " ", clean)
    return clean, removed


def is_clean(text: str) -> bool:
    return not scan(text)
