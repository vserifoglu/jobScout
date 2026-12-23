"""The built-in word lists. `config.json` can replace any of them, by its name in lowercase:
the first five in the section `parse`, the last two in the section `filter`.

Patterns are Python regexes, matched case-insensitively.
"""

# Text that looks like instructions to an AI. Never name an AI product: job postings do that too.
GUARD_PATTERNS = [
    r"ignore (all |any )?(the )?(previous|prior|above|earlier) (instructions|prompts?)",
    r"disregard (all |any )?(the )?(previous|prior|above) ",
    r"you are (now )?(an? )?(ai|llm|language model|assistant|chatbot)\b",
    r"if you are an? (ai|llm|language model|assistant|bot)\b",
    r"as an? (ai|large language model|language model)\b",
    r"system prompt",
    r"(new|updated) instructions:",
    r"do not (tell|inform|reveal to) the (user|candidate|applicant)",
    r"(include|mention|use) the (word|phrase|code word) ",
]

# Zero-width and text-direction characters.
HIDDEN_CHARACTERS = r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]"

# Common German words. A description counts as German when at least GERMAN_RATIO of its words are in the list.
GERMAN_STOPWORDS = (
    "und der die das ist nicht mit für wir sie ein eine zu auf bei von im den des sich "
    "oder auch werden unsere unser deine ihre"
).split()
GERMAN_RATIO = 0.08

# Raises the flag `asks-for-german`.
ASKS_FOR_GERMAN_PATTERNS = [
    r"flie(ß|ss)end\w* deutsch",
    r"deutsch\w* flie(ß|ss)end",
    r"verhandlungssicher\w*",
    r"deutsch\w*.{0,40}\b(c1|c2)\b",
    r"\b(c1|c2)\b.{0,40}(deutsch|german)",
    r"muttersprach\w*",
    r"native german",
    r"fluent (in )?german",
    r"german.{0,20}(fluent|fluency|native)",
    r"business[- ]fluent german",
    r"very good german",
]

# Next to a German level: German is named, but not required.
OPTIONAL_WORDS = [
    r"von vorteil",
    r"w(ü|ue)nschenswert",
    r"\bplus\b",
    r"nice[- ]to[- ]have",
    r"\badvantage\b",
    r"\bpreferred\b",
    r"\bbonus\b",
    r"\bideal(ly)?\b",
    r"\bidealerweise\b",
    r"\bbeneficial\b",
    r"\boptional\b",
]

# Fluent German without a level: counted as C1.
FLUENT_WORDS = [
    r"flie(ß|ss)end\w* deutsch",
    r"deutsch\w* flie(ß|ss)end",
    r"verhandlungssicher\w* (in )?deutsch",
    r"deutsch\w* verhandlungssicher",
    r"deutsch\w* als muttersprache",
    r"muttersprachl\w* deutsch",
    r"deutsch\w* auf muttersprach\w*",
    r"native german",
    r"german native",
    r"fluent (in )?german",
    r"german (language )?(skills )?(at )?(fluent|fluency)",
    r"business[- ]fluent german",
    r"(very good|excellent|perfect) (command of )?german",
    r"(sehr gute|ausgezeichnete|exzellente) deutsch\w*",
    r"sehr gutes deutsch",
]
