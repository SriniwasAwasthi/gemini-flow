"""
Languages Catalog & Multilingual Intelligence for Gemini Flow.
Provides the curated catalog of verified, officially supported ASR languages
(Gemini, Groq Whisper Large v3 Turbo, Deepgram Nova-3, and Offline English),
excluding undefined or unsupported regional dialects.
Supports live search, region filtering, backend compatibility checks, and strict
target language AI prompt conditioning.
"""
from dataclasses import dataclass, asdict
from typing import List, Dict, Optional, Any, Tuple, Set
import difflib


@dataclass
class LanguageItem:
    code: str           # ISO 639-1 / 639-3 code (e.g., 'mr', 'hi', 'en', 'es')
    name: str           # English name (e.g., 'Marathi', 'Spanish')
    native_name: str    # Native script name (e.g., 'मराठी', 'Español')
    region: str         # Region category
    flag: str           # Flag emoji or regional symbol
    script: str         # Writing script (e.g., 'Devanagari', 'Latin')
    sample_hints: str = "" # Acoustic/grammatical cue words for LLM priming

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LanguageItem":
        return cls(**data)


# Region categories for quick filtering
REGION_ALL = "All"
REGION_INDIAN = "Indian & South Asian"
REGION_EUROPEAN = "Major European"
REGION_ASIAN = "East & Southeast Asian"
REGION_MIDDLE_EAST = "Middle Eastern & Central Asian"
REGION_AFRICAN = "African"
REGION_AMERICAS = "Americas & Indigenous"

REGIONS = [
    REGION_ALL,
    REGION_INDIAN,
    REGION_EUROPEAN,
    REGION_ASIAN,
    REGION_MIDDLE_EAST,
    REGION_AFRICAN,
    REGION_AMERICAS
]


LANGUAGES_DB: List[LanguageItem] = [
    # =========================================================================
    # 1. INDIAN & SOUTH ASIAN LANGUAGES (16 Supported Languages)
    # =========================================================================
    LanguageItem("mr", "Marathi", "मराठी", REGION_INDIAN, "🇮🇳", "Devanagari", "आहे, नाही, करतो, बोलतो, नमस्कार, कसे आहात, छान, आज"),
    LanguageItem("hi", "Hindi", "हिन्दी", REGION_INDIAN, "🇮🇳", "Devanagari", "है, नहीं, करता, बोलता, नमस्ते, कैसे हैं, अच्छा, आज"),
    LanguageItem("sa", "Sanskrit", "संस्कृतम्", REGION_INDIAN, "🇮🇳", "Devanagari", "अस्ति, नास्ति, करोति, वदति, नमस्ते, कथम् अस्ति"),
    LanguageItem("ta", "Tamil", "தமிழ்", REGION_INDIAN, "🇮🇳", "Tamil", "வணக்கம், எப்படி இருக்கிறீர்கள், ஆம், இல்லை, நன்றி"),
    LanguageItem("te", "Telugu", "తెలుగు", REGION_INDIAN, "🇮🇳", "Telugu", "నమస్కారం, ఎలా ఉన్నారు, అవును, కాదు, ధన్యవాదాలు"),
    LanguageItem("kn", "Kannada", "ಕನ್ನಡ", REGION_INDIAN, "🇮🇳", "Kannada", "ನಮಸ್ಕಾರ, ಹೇಗಿದ್ದೀರಾ, ಹೌದು, ಇಲ್ಲ, ಧನ್ಯವಾದಗಳು"),
    LanguageItem("ml", "Malayalam", "മലയാളം", REGION_INDIAN, "🇮🇳", "Malayalam", "നമസ്കാരം, എങ്ങനെയുണ്ട്, അതെ, അല്ല, നന്ദി"),
    LanguageItem("bn", "Bengali", "বাংলা", REGION_INDIAN, "🇮🇳", "Bengali", "নমস্কার, কেমন আছেন, হ্যাঁ, না, ধন্যবাদ"),
    LanguageItem("gu", "Gujarati", "ગુજરાતી", REGION_INDIAN, "🇮🇳", "Gujarati", "નમસ્તે, કેમ છો, હા, ના, આભાર"),
    LanguageItem("pa", "Punjabi", "ਪੰਜਾਬੀ", REGION_INDIAN, "🇮🇳", "Gurmukhi", "ਸਤਿ ਸ੍ਰੀ ਅਕਾਲ, ਕਿਵੇਂ ਹੋ, ਹਾਂ, ਨਹੀਂ, ਧੰਨਵਾਦ"),
    LanguageItem("as", "Assamese", "অসমীয়া", REGION_INDIAN, "🇮🇳", "Bengali", "নমস্কাৰ, কেনে আছে, হয়, নহয়, ধন্যবাদ"),
    LanguageItem("ur", "Urdu", "اردو", REGION_INDIAN, "🇵🇰", "Arabic", "السلام علیکم, آپ کیسے ہیں, جی ہاں, نہیں, شکریہ"),
    LanguageItem("ne", "Nepali", "नेपाली", REGION_INDIAN, "🇳🇵", "Devanagari", "नमस्ते, तपाईँलाई कस्तो छ, हो, होइन, धन्यवाद"),
    LanguageItem("sd", "Sindhi", "سنڌي / सिन्धी", REGION_INDIAN, "🇮🇳", "Arabic / Devanagari", "سلام, توهان ڪيئن آهيو, ها, نه, مهرباني"),
    LanguageItem("si", "Sinhala", "සිංහල", REGION_INDIAN, "🇱🇰", "Sinhala", "ආයුබෝවන්, කොහොමද, ඔව්, නැහැ, ස්තූතියි"),
    LanguageItem("bo", "Tibetan", "བོད་སྐད་", REGION_INDIAN, "🇮🇳", "Tibetan", "བཀྲ་ཤིས་བདེ་ལེགས, ཁྱེད་རང་སྐུ་གཟུགས་བདེ་པོ་ཡིན་པས"),

    # =========================================================================
    # 2. MAJOR EUROPEAN LANGUAGES (41 Supported Languages)
    # =========================================================================
    LanguageItem("en", "English", "English", REGION_EUROPEAN, "🌐", "Latin", "hello, how are you, yes, no, thank you"),
    LanguageItem("es", "Spanish", "Español", REGION_EUROPEAN, "🇪🇸", "Latin", "hola, cómo estás, sí, no, gracias, por favor"),
    LanguageItem("fr", "French", "Français", REGION_EUROPEAN, "🇫🇷", "Latin", "bonjour, comment allez-vous, oui, non, merci"),
    LanguageItem("de", "German", "Deutsch", REGION_EUROPEAN, "🇩🇪", "Latin", "guten Tag, wie geht es dir, ja, nein, danke"),
    LanguageItem("it", "Italian", "Italiano", REGION_EUROPEAN, "🇮🇹", "Latin", "ciao, come stai, sì, no, grazie, per favore"),
    LanguageItem("pt", "Portuguese", "Português", REGION_EUROPEAN, "🇵🇹", "Latin", "olá, como vai você, sim, não, obrigado"),
    LanguageItem("ru", "Russian", "Русский", REGION_EUROPEAN, "🇷🇺", "Cyrillic", "здравствуйте, как дела, да, нет, спасибо"),
    LanguageItem("nl", "Dutch", "Nederlands", REGION_EUROPEAN, "🇳🇱", "Latin", "hallo, hoe gaat het, ja, nee, dank je"),
    LanguageItem("pl", "Polish", "Polski", REGION_EUROPEAN, "🇵🇱", "Latin", "cześć, jak się masz, tak, nie, dziękuję"),
    LanguageItem("sv", "Swedish", "Svenska", REGION_EUROPEAN, "🇸🇪", "Latin", "hej, hur mår du, ja, nej, tack"),
    LanguageItem("uk", "Ukrainian", "Українська", REGION_EUROPEAN, "🇺🇦", "Cyrillic", "привіт, як справи, так, ні, дякую"),
    LanguageItem("el", "Greek", "Ελληνικά", REGION_EUROPEAN, "🇬🇷", "Greek", "γεια σας, πώς είστε, ναι, όχι, ευχαριστώ"),
    LanguageItem("cs", "Czech", "Čeština", REGION_EUROPEAN, "🇨🇿", "Latin", "ahoj, jak se máš, ano, ne, děkuji"),
    LanguageItem("ro", "Romanian", "Română", REGION_EUROPEAN, "🇷🇴", "Latin", "salut, ce mai faci, da, nu, mulțumesc"),
    LanguageItem("hu", "Hungarian", "Magyar", REGION_EUROPEAN, "🇭🇺", "Latin", "szia, hogy vagy, igen, nem, köszönöm"),
    LanguageItem("da", "Danish", "Dansk", REGION_EUROPEAN, "🇩🇰", "Latin", "hej, hvordan har du det, ja, nej, tak"),
    LanguageItem("fi", "Finnish", "Suomi", REGION_EUROPEAN, "🇫🇮", "Latin", "hei, mitä kuuluu, kyllä, ei, kiitos"),
    LanguageItem("no", "Norwegian", "Norsk", REGION_EUROPEAN, "🇳🇴", "Latin", "hei, hvordan har du det, ja, nei, takk"),
    LanguageItem("nn", "Norwegian Nynorsk", "Nynorsk", REGION_EUROPEAN, "🇳🇴", "Latin", "hei, korleis har du det, ja, nei, takk"),
    LanguageItem("sk", "Slovak", "Slovenčina", REGION_EUROPEAN, "🇸🇰", "Latin", "ahoj, ako sa máš, áno, nie, ďakujem"),
    LanguageItem("hr", "Croatian", "Hrvatski", REGION_EUROPEAN, "🇭🇷", "Latin", "bok, kako si, da, ne, hvala"),
    LanguageItem("bg", "Bulgarian", "Български", REGION_EUROPEAN, "🇧🇬", "Cyrillic", "здравейте, как сте, да, не, благодаря"),
    LanguageItem("sr", "Serbian", "Српски", REGION_EUROPEAN, "🇷🇸", "Cyrillic / Latin", "здраво, како си, да, не, хвала"),
    LanguageItem("ca", "Catalan", "Català", REGION_EUROPEAN, "🇪🇸", "Latin", "hola, com estàs, sí, no, gràcies"),
    LanguageItem("eu", "Basque", "Euskara", REGION_EUROPEAN, "🇪🇸", "Latin", "kaixo, nola zaude, bai, ez, eskerrik asko"),
    LanguageItem("gl", "Galician", "Galego", REGION_EUROPEAN, "🇪🇸", "Latin", "ola, como estás, si, non, grazas"),
    LanguageItem("cy", "Welsh", "Cymraeg", REGION_EUROPEAN, "🇬🇧", "Latin", "helo, sut wyt ti, ie, na, diolch"),
    LanguageItem("is", "Icelandic", "Íslenska", REGION_EUROPEAN, "🇮🇸", "Latin", "halló, hvernig hefurðu það, já, nei, takk"),
    LanguageItem("sq", "Albanian", "Shqip", REGION_EUROPEAN, "🇦🇱", "Latin", "përshëndetje, si jeni, po, jo, faleminderit"),
    LanguageItem("lt", "Lithuanian", "Lietuvių", REGION_EUROPEAN, "🇱🇹", "Latin", "labas, kaip sekasi, taip, ne, ačiū"),
    LanguageItem("lv", "Latvian", "Latviešu", REGION_EUROPEAN, "🇱🇻", "Latin", "sveiki, kā tev iet, jā, nē, paldies"),
    LanguageItem("et", "Estonian", "Eesti", REGION_EUROPEAN, "🇪🇪", "Latin", "tere, kuidas läheb, jah, ei, aitäh"),
    LanguageItem("sl", "Slovenian", "Slovenščina", REGION_EUROPEAN, "🇸🇮", "Latin", "živijo, kako si, da, ne, hvala"),
    LanguageItem("bs", "Bosnian", "Bosanski", REGION_EUROPEAN, "🇧🇦", "Latin", "zdravo, kako si, da, ne, hvala"),
    LanguageItem("mk", "Macedonian", "Македонски", REGION_EUROPEAN, "🇲🇰", "Cyrillic", "здраво, како си, да, не, благодарам"),
    LanguageItem("mt", "Maltese", "Malti", REGION_EUROPEAN, "🇲🇹", "Latin", "bonġu, kif int, iva, le, grazzi"),
    LanguageItem("lb", "Luxembourgish", "Lëtzebuergesch", REGION_EUROPEAN, "🇱🇺", "Latin", "moien, wéi geet et, jo, nee, merci"),
    LanguageItem("be", "Belarusian", "Беларуская", REGION_EUROPEAN, "🇧🇾", "Cyrillic", "прывітанне, як справы, так, не, дзякуй"),
    LanguageItem("fo", "Faroese", "Føroyskt", REGION_EUROPEAN, "🇫🇴", "Latin", "halló, hvussu gongur, ja, nei, takk"),
    LanguageItem("br", "Breton", "Brezhoneg", REGION_EUROPEAN, "🇫🇷", "Latin", "demat, penaos emañ kont, ya, nann, trugarez"),
    LanguageItem("oc", "Occitan", "Occitan", REGION_EUROPEAN, "🇫🇷", "Latin", "adieu, coma va, òc, non, mercé"),
    LanguageItem("yi", "Yiddish", "ייִדיש", REGION_EUROPEAN, "🇮🇱", "Hebrew", "שלום־עליכם, װאָס מאַכסטו, יאָ, נײן, אַ דאַנק"),
    LanguageItem("la", "Latin", "Latina", REGION_EUROPEAN, "🏛️", "Latin", "salve, quomodo vales, ita, minime, gratias"),

    # =========================================================================
    # 3. EAST & SOUTHEAST ASIAN LANGUAGES (16 Supported Languages)
    # =========================================================================
    LanguageItem("ja", "Japanese", "日本語", REGION_ASIAN, "🇯🇵", "Japanese", "こんにちは, どうですか, はい, いいえ, ありがとう, です, ます"),
    LanguageItem("zh-CN", "Chinese (Simplified)", "简体中文", REGION_ASIAN, "🇨🇳", "Simplified Han", "你好, 你好吗, 是的, 不是, 谢谢, 请"),
    LanguageItem("zh-TW", "Chinese (Traditional)", "繁體中文", REGION_ASIAN, "🇹🇼", "Traditional Han", "你好, 你好嗎, 是的, 不是, 謝謝, 請"),
    LanguageItem("yue", "Cantonese", "粵語 / 廣東話", REGION_ASIAN, "🇭🇰", "Traditional Han", "雷好, 點呀, 係, 唔係, 多謝, 唔該"),
    LanguageItem("ko", "Korean", "한국어", REGION_ASIAN, "🇰🇷", "Hangul", "안녕하세요, 어떻게 지내세요, 네, 아니요, 감사합니다"),
    LanguageItem("vi", "Vietnamese", "Tiếng Việt", REGION_ASIAN, "🇻🇳", "Latin", "xin chào, bạn khỏe không, có, không, cảm ơn"),
    LanguageItem("th", "Thai", "ไทย", REGION_ASIAN, "🇹🇭", "Thai", "สวัสดี, สบายดีไหม, ใช่, ไม่, ขอบคุณ, ครับ, ค่ะ"),
    LanguageItem("id", "Indonesian", "Bahasa Indonesia", REGION_ASIAN, "🇮🇩", "Latin", "halo, apa kabar, ya, tidak, terima kasih"),
    LanguageItem("ms", "Malay", "Bahasa Melayu", REGION_ASIAN, "🇲🇾", "Latin", "helo, apa khabar, ya, tidak, terima kasih"),
    LanguageItem("tl", "Tagalog / Filipino", "Wikang Filipino", REGION_ASIAN, "🇵🇭", "Latin", "kamusta, mabuti, oo, hindi, salamat"),
    LanguageItem("my", "Burmese", "မြန်မာဘာသာ", REGION_ASIAN, "🇲🇲", "Burmese", "မင်္ဂလာပါ, နေကောင်းလား, ဟုတ်တယ်, မဟုတ်ဘူး, ကျေးဇူးတင်ပါတယ်"),
    LanguageItem("km", "Khmer", "ភាសាខ្មែរ", REGION_ASIAN, "🇰🇭", "Khmer", "សួស្តី, តើអ្នកសុខសប្បាយទេ, បាទ, ទេ, អរគុណ"),
    LanguageItem("lo", "Lao", "ພາສາລາວ", REGION_ASIAN, "🇱🇦", "Lao", "ສະບາຍດີ, ສະບາຍດີບໍ, ແມ່ນ, ບໍ່, ຂອບໃຈ"),
    LanguageItem("mn", "Mongolian", "Монгол хэл", REGION_ASIAN, "🇲🇳", "Cyrillic", "сайн байна уу, ямар байна, тийм, үгүй, баярлалаа"),
    LanguageItem("jv", "Javanese", "Basa Jawa", REGION_ASIAN, "🇮🇩", "Latin", "sugeng rawuh, piye kabare, iya, ora, matur nuwun"),
    LanguageItem("su", "Sundanese", "Basa Sunda", REGION_ASIAN, "🇮🇩", "Latin", "wilujeng sumping, kumaha damang, muhun, henteu, hatur nuhun"),

    # =========================================================================
    # 4. MIDDLE EASTERN & CENTRAL ASIAN LANGUAGES (14 Supported Languages)
    # =========================================================================
    LanguageItem("ar", "Arabic (Standard)", "العربية الفصحى", REGION_MIDDLE_EAST, "🇸🇦", "Arabic", "مرحبا, كيف حالك, نعم, لا, شكرا, السلام عليكم"),
    LanguageItem("fa", "Persian / Farsi", "فارسی", REGION_MIDDLE_EAST, "🇮🇷", "Arabic", "سلام, حال شما چطوره, بله, خیر, خیلی ممنون"),
    LanguageItem("tg", "Tajik", "Тоҷикӣ", REGION_MIDDLE_EAST, "🇹🇯", "Cyrillic", "салом, аҳволатон чӣ хел, ҳа, не, раҳмат"),
    LanguageItem("ps", "Pashto", "پښتو", REGION_MIDDLE_EAST, "🇦🇫", "Arabic", "سلام, څنګه یاست, هو, نه, مننه"),
    LanguageItem("he", "Hebrew", "עברית", REGION_MIDDLE_EAST, "🇮🇱", "Hebrew", "שלום, מה שלומך, כן, לא, תודה, בבקשה"),
    LanguageItem("tr", "Turkish", "Türkçe", REGION_MIDDLE_EAST, "🇹🇷", "Latin", "merhaba, nasılsın, evet, hayır, teşekkür ederim"),
    LanguageItem("az", "Azerbaijani", "Azərbaycan dili", REGION_MIDDLE_EAST, "🇦🇿", "Latin", "salam, necəsən, bəli, xeyr, çox sağ olun"),
    LanguageItem("tk", "Turkmen", "Türkmençe", REGION_MIDDLE_EAST, "🇹🇲", "Latin", "salam, gurgunmysyňyz, hawa, ýok, sag boluň"),
    LanguageItem("uz", "Uzbek", "Oʻzbekcha", REGION_MIDDLE_EAST, "🇺🇿", "Latin", "salom, qalaysiz, ha, yoʻq, rahmat"),
    LanguageItem("kk", "Kazakh", "Қазақ тілі", REGION_MIDDLE_EAST, "🇰🇿", "Cyrillic", "сәлеметсіз бе, қалыңыз қалай, иә, жоқ, рақмет"),
    LanguageItem("ka", "Georgian", "ქართული", REGION_MIDDLE_EAST, "🇬🇪", "Georgian", "გამარჯობა, როგორ ხარ, დიახ, არა, გმადლობთ"),
    LanguageItem("hy", "Armenian", "Հայերեն", REGION_MIDDLE_EAST, "🇦🇲", "Armenian", "բարև, ինչպե՞ս եք, այո, ոչ, շնորհակալություն"),
    LanguageItem("tt", "Tatar", "Татар теле", REGION_MIDDLE_EAST, "🇷🇺", "Cyrillic", "сәлам, хәлләр ничек, әйе, юк, рәхмәт"),
    LanguageItem("ba", "Bashkir", "Башҡорт теле", REGION_MIDDLE_EAST, "🇷🇺", "Cyrillic", "һаумыһығыҙ, хәлдәр нисек, эйе, юҡ, рәхмәт"),

    # =========================================================================
    # 5. AFRICAN LANGUAGES (9 Supported Languages)
    # =========================================================================
    LanguageItem("sw", "Swahili", "Kiswahili", REGION_AFRICAN, "🇰🇪", "Latin", "habari, jambo, ndiyo, hapana, asante, tafadhali"),
    LanguageItem("am", "Amharic", "አማርኛ", REGION_AFRICAN, "🇪🇹", "Ge'ez", "ሰላም, እንደምን አለህ, አዎ, አይደለም, አመሰግናለሁ"),
    LanguageItem("yo", "Yoruba", "Èdè Yorùbá", REGION_AFRICAN, "🇳🇬", "Latin", "báwo ni, ṣé àlááfíà ni, bẹ́ẹ̀ni, rárá, eṣé"),
    LanguageItem("ha", "Hausa", "Harshen Hausa", REGION_AFRICAN, "🇳🇬", "Latin", "sannu, yaya kake, eh, a'a, na gode"),
    LanguageItem("af", "Afrikaans", "Afrikaans", REGION_AFRICAN, "🇿🇦", "Latin", "hallo, hoe gaan dit, ja, nee, dankie"),
    LanguageItem("so", "Somali", "Af-Soomaali", REGION_AFRICAN, "🇸🇴", "Latin", "nabad, see tahay, haa, maya, mahadsanid"),
    LanguageItem("sn", "Shona", "chiShona", REGION_AFRICAN, "🇿🇼", "Latin", "mhoro, wakadii, hongu, kwete, maita basa"),
    LanguageItem("ln", "Lingala", "Lingála", REGION_AFRICAN, "🇨🇩", "Latin", "mbote, sango nini, iyo, te, matondi"),
    LanguageItem("mg", "Malagasy", "Fiteny Malagasy", REGION_AFRICAN, "🇲🇬", "Latin", "manahoana, manao ahoana ianao, eny, tsia, misaotra"),

    # =========================================================================
    # 6. AMERICAS & PACIFIC LANGUAGES (3 Supported Languages)
    # =========================================================================
    LanguageItem("haw", "Hawaiian", "ʻŌlelo Hawaiʻi", REGION_AMERICAS, "🌺", "Latin", "aloha, pehea ʻoe, ʻae, ʻaʻole, mahalo"),
    LanguageItem("mi", "Maori", "Te Reo Māori", REGION_AMERICAS, "🇳🇿", "Latin", "kia ora, kei te pēhea koe, āe, kāore, ngā mihi"),
    LanguageItem("ht", "Haitian Creole", "Kreyòl Ayisyen", REGION_AMERICAS, "🇭🇹", "Latin", "bonjou, kouman ou ye, wi, non, mèsi"),
]

# Deepgram Nova-3 officially supported ISO codes (core subset of LANGUAGES_DB)
DEEPGRAM_NOVA3_CODES: Set[str] = {
    "en", "es", "fr", "de", "hi", "it", "pt", "nl", "ja", "ko",
    "zh-cn", "zh-tw", "ru", "pl", "tr", "uk", "sv", "da", "no",
    "fi", "id", "ms", "vi", "th", "el", "cs", "ro", "hu", "bg",
    "sk", "ca", "et", "lv", "lt",
}


# Fast lookup dictionaries
_BY_NAME: Dict[str, LanguageItem] = {lang.name.lower(): lang for lang in LANGUAGES_DB}
_BY_CODE: Dict[str, LanguageItem] = {lang.code.lower(): lang for lang in LANGUAGES_DB}


def get_all_languages() -> List[LanguageItem]:
    """Returns the curated catalog of verified supported languages."""
    return list(LANGUAGES_DB)


def get_supported_backends(lang_code_or_name: str) -> List[str]:
    """Returns the list of ASR backends supporting the given language."""
    item = get_language_by_code(lang_code_or_name) or get_language_by_name(lang_code_or_name)
    code = (item.code if item else str(lang_code_or_name or "")).strip().lower()
    if not code:
        return []
    backends = ["Gemini", "Groq Whisper"]
    if code in DEEPGRAM_NOVA3_CODES or code.split("-")[0] in DEEPGRAM_NOVA3_CODES:
        backends.append("Deepgram Nova-3")
    if code == "en" or code.startswith("en-"):
        backends.append("Offline (.en)")
    return backends


def is_language_supported_by_backend(lang_code_or_name: str, backend: str) -> bool:
    """Checks whether a specific ASR backend supports the given language."""
    item = get_language_by_code(lang_code_or_name) or get_language_by_name(lang_code_or_name)
    code = (item.code if item else str(lang_code_or_name or "")).strip().lower()
    b_low = (backend or "").strip().lower()
    if b_low in ("gemini", "groq", "groq_whisper"):
        return item is not None
    if b_low in ("deepgram", "deepgram-nova-3"):
        return code in DEEPGRAM_NOVA3_CODES or code.split("-")[0] in DEEPGRAM_NOVA3_CODES
    if b_low in ("offline", "faster_whisper", "whisper", "moonshine", "local"):
        return code == "en" or code.startswith("en-")
    return item is not None


def get_language_by_name(name: str) -> Optional[LanguageItem]:
    """Retrieves LanguageItem by case-insensitive English name."""
    if not name:
        return None
    return _BY_NAME.get(name.strip().lower())


def get_language_by_code(code: str) -> Optional[LanguageItem]:
    """Retrieves LanguageItem by code (e.g. 'mr', 'hi', 'en')."""
    if not code:
        return None
    return _BY_CODE.get(code.strip().lower())


def search_languages(query: str, region_filter: Optional[str] = None) -> List[LanguageItem]:
    """
    Searches languages matching query across name, native name, code, script, or region.
    Supports quick region filtering.
    """
    q = (query or "").strip().lower()
    results = []

    for lang in LANGUAGES_DB:
        if region_filter and region_filter != REGION_ALL and lang.region != region_filter:
            continue

        if not q:
            results.append(lang)
            continue

        if (
            q in lang.name.lower()
            or q in lang.native_name.lower()
            or q == lang.code.lower()
            or q in lang.region.lower()
            or q in lang.script.lower()
        ):
            results.append(lang)

    return results


# =========================================================================
# 7. FUZZY SEARCH, ALIAS DICTIONARY & SUGGESTIONS
# =========================================================================

LANGUAGE_ALIASES: Dict[str, List[str]] = {
    "marathi": ["marati", "marathe", "marath", "mrathi", "maharashtra", "मराठी"],
    "hindi": ["hindustani", "hind", "hindee", "हिन्दी", "हिंदी"],
    "sanskrit": ["samskritam", "sanskriti", "sanscrit", "संस्कृत", "संस्कृतम्"],
    "bhojpuri": ["bhojpur", "bihar", "bhojpury", "भोजपुरी"],
    "german": ["germany", "deutsch", "deutsche", "allemand", "aleman"],
    "french": ["france", "français", "francais"],
    "spanish": ["spain", "español", "espanol", "castilian", "castellano"],
    "russian": ["russia", "russan", "rusian", "русский"],
    "latin": ["latina", "latino", "rome", "roman", "latn", "ancient latin"],
    "yiddish": ["idish", "yidish", "yiddsh", "jewish", "ייִדיश", "ייִדיש"],
    "romansh": ["romance", "romanch", "rumantsch", "rhaeto-romance", "romash"],
    "romanian": ["romance", "romania", "română", "romana"],
    "italian": ["italy", "italia", "italiano"],
    "portuguese": ["portugal", "brazil", "brasil", "português", "portugues"],
    "dutch": ["netherlands", "holland", "nederlands"],
    "japanese": ["japan", "nihongo", "日本語"],
    "chinese (simplified)": ["china", "mandarin", "chinese", "zhongwen", "中文"],
    "chinese (traditional)": ["taiwan", "traditional chinese", "繁體中文"],
    "cantonese": ["canton", "hong kong", "yue", "廣東話"],
    "korean": ["korea", "hangul", "한국어"],
    "arabic (standard)": ["arab", "arabic", "arabia", "عربي", "العربية"],
    "persian / farsi": ["iran", "persia", "farsi", "فارسی"],
    "turkish": ["turkey", "türkiye", "türkçe"],
    "greek": ["greece", "hellenic", "ελληνικά"],
    "swedish": ["sweden", "svenska"],
    "norwegian": ["norway", "norsk"],
    "danish": ["denmark", "dansk"],
    "finnish": ["finland", "suomi"],
    "polish": ["poland", "polski"],
    "czech": ["czechia", "čeština"],
    "hungarian": ["hungary", "magyar"],
    "ukrainian": ["ukraine", "українська"],
    "vietnamese": ["vietnam", "tiếng việt"],
    "thai": ["thailand", "ภาษาไทย"],
    "indonesian": ["indonesia", "bahasa indonesia"],
    "tagalog / filipino": ["philippines", "filipino", "tagalog"],
    "swahili": ["kenya", "tanzania", "kiswahili"],
    "tamil": ["tamil nadu", "தமிழ்"],
    "telugu": ["andhra", "telangana", "తెలుగు"],
    "kannada": ["karnataka", "ಕನ್ನಡ"],
    "malayalam": ["kerala", "മലയാളം"],
    "bengali": ["bangla", "bengal", "bangladesh", "বাংলা"],
    "gujarati": ["gujarat", "ગુજરાતી"],
    "punjabi": ["punjab", "ਪੰਜਾਬੀ"],
    "odia": ["orissa", "odisha", "ଓଡ଼ିଆ"],
    "assamese": ["assam", "অসমীয়া"],
    "urdu": ["pakistan", "اردو"],
    "nepali": ["nepal", "नेपाली"],
    "sinhala": ["sri lanka", "සිංහල"]
}


def _calculate_match_score(query: str, lang: LanguageItem) -> float:
    """
    Computes a relevance score (0.0 to 1.0) for a query string against a LanguageItem.
    Handles exact, substring, alias, subsequence, and SequenceMatcher fuzzy similarity.
    """
    q = query.lower().strip()
    if not q:
        return 1.0

    name_lower = lang.name.lower()
    native_lower = lang.native_name.lower()
    code_lower = lang.code.lower()
    reg_lower = lang.region.lower()
    script_lower = lang.script.lower()

    # 1. Exact matches
    if q == name_lower or q == code_lower:
        return 1.0
    if q == native_lower:
        return 0.98

    # 2. Substring in primary fields
    if q in name_lower:
        return 0.90 + (len(q) / max(len(name_lower), 1)) * 0.08
    if q in native_lower or q == code_lower:
        return 0.88
    if q in reg_lower or q in script_lower:
        return 0.85

    # 3. Check alias dictionary
    aliases = LANGUAGE_ALIASES.get(name_lower, [])
    for a in aliases:
        if q == a:
            return 0.95
        if q in a or a in q:
            return 0.87
        if difflib.SequenceMatcher(None, q, a).ratio() >= 0.75:
            return 0.82

    # 4. Subsequence matching (letters in query appear in language name in order)
    it = iter(name_lower)
    if all(c in it for c in q):
        return 0.75 + (len(q) / max(len(name_lower), 1)) * 0.10

    # 5. Fuzzy ratio on name & native name
    ratio_name = difflib.SequenceMatcher(None, q, name_lower).ratio()
    if ratio_name >= 0.60:
        return ratio_name * 0.85

    ratio_native = difflib.SequenceMatcher(None, q, native_lower).ratio()
    if ratio_native >= 0.65:
        return ratio_native * 0.80

    return 0.0


def fuzzy_search_languages(
    query: str,
    region_filter: Optional[str] = None,
    threshold: float = 0.50
) -> Tuple[List[LanguageItem], List[str]]:
    """
    Performs typo-tolerant, alias-aware search across all supported languages.
    Returns:
      - List[LanguageItem] sorted by match score descending.
      - List[str] of suggested language names (for 'Did you mean:' chips).
    """
    q = (query or "").strip().lower()
    if not q:
        all_langs = search_languages("", region_filter)
        return all_langs, []

    scored_langs: List[Tuple[LanguageItem, float]] = []

    for lang in LANGUAGES_DB:
        if region_filter and region_filter != REGION_ALL and lang.region != region_filter:
            continue

        score = _calculate_match_score(q, lang)
        if score >= threshold:
            scored_langs.append((lang, score))

    scored_langs.sort(key=lambda x: x[1], reverse=True)
    matched_items = [item[0] for item in scored_langs]

    # Suggestions: pick top 3-4 distinct language names with high scores
    suggestions: List[str] = []
    for lang, score in scored_langs[:4]:
        if lang.name not in suggestions:
            suggestions.append(lang.name)

    return matched_items, suggestions


def format_language_prompt_instruction(selected_languages: Optional[List[str]]) -> str:
    """
    Constructs a strict, targeted AI system prompt constraint based on user's selected languages.
    Ensures Gemini accurately conditions audio recognition and outputs exclusively in the user's
    active authorized languages and scripts, preventing unselected language leaks and phonetic Romanization.
    """
    selected_set = {s.strip().lower() for s in (selected_languages or []) if s and s.strip()}

    # Case 1: Default / English Mode (0 selected or only English selected)
    # The user configured English Only (Default). Unselected languages (like Gujarati, German, Mexican Spanish,
    # Italian, Hindi, Marathi, etc.) must NOT output in foreign scripts OR Romanized transliteration;
    # they are automatically and accurately translated into meaningful, articulate English prose!
    if not selected_set or (len(selected_set) == 1 and ("english" in selected_set or "en" in selected_set)):
        return (
            "\n\n[Active Spoken Language Constraint - English Only (Default)]:\n"
            "The user has configured speech recognition for English ONLY. All unselected regional and foreign languages are strictly EXCLUDED from direct native script output.\n"
            "1. STRICT ENGLISH PROSE OUTPUT: Output MUST be exclusively in standard English prose using Latin script.\n"
            "2. MANDATORY MEANINGFUL TRANSLATION: If the speaker speaks in ANY non-English language (such as Gujarati, German, Mexican Spanish, Italian, Hindi, Marathi, Russian, French, etc.), accurately and naturally TRANSLATE the spoken thoughts directly into meaningful, articulate English sentences.\n"
            "3. ABSOLUTE PROHIBITION ON ROMANIZED TRANSLITERATION:\n"
            "   Under NO circumstances should you output phonetic Romanized transliterations (e.g. NEVER write 'majama', 'kem cho', 'kya chal raha hai', 'wie geht es dir', 'como estas', 'namaste'). You must translate the actual MEANING into proper English vocabulary (for example, translate Gujarati 'મજામાં?' into 'How are you?' or 'Are you doing well?', and Hindi 'क्या चल रहा है?' into 'What is going on?').\n"
            "4. 100% CONTENT INTEGRITY: Faithfully preserve all facts, times, dates, numbers, technical terms, and intended logic without omission or hallucination.\n"
            "5. Eliminate filler stutters and hesitation sounds ('um', 'uh', 'like') while inserting proper capitalization and punctuation."
        )

    # Case 2: Universal Mode (All supported languages explicitly selected)
    if "all" in selected_set or len(selected_set) >= len(LANGUAGES_DB):
        return (
            "\n\n[Active Spoken Languages - Universal Multilingual Mode (All Supported Languages Selected)]:\n"
            "The user has explicitly activated Universal Multilingual Mode across all supported languages.\n"
            "1. AUTHENTIC NATIVE SCRIPT TRANSCRIPTION: Accurately detect whichever language the speaker speaks and transcribe directly into that language's authentic native script and vocabulary:\n"
            "   - Gujarati speech -> Gujarati script (ગુજરાતી, e.g. 'નમસ્તે', 'કેમ છો', 'મજામાં')\n"
            "   - German speech -> German (Deutsch) with correct umlauts (ä, ö, ü, ß)\n"
            "   - Mexican Spanish speech -> Mexican Spanish (Español) with proper punctuation (¿, ¡, ñ)\n"
            "   - Italian speech -> Italian (Italiano)\n"
            "   - Hindi speech -> Devanagari script (हिन्दी)\n"
            "   - Marathi speech -> Devanagari script (मराठी) with authentic Marathi vocabulary ('आहे', 'नाही', 'करतो', 'कसे आहात')\n"
            "   - Sanskrit speech -> Devanagari script (संस्कृतम्)\n"
            "   - Russian speech -> Cyrillic script (Русский)\n"
            "   - Japanese -> Japanese (日本語), Chinese -> Chinese (中文), Arabic -> Arabic (العربية)\n"
            "   - All other Indian, European, Asian, Middle Eastern, and African languages -> Their authentic native scripts.\n"
            "2. ABSOLUTE PROHIBITION ON ROMANIZED TRANSLITERATION:\n"
            "   NEVER output phonetic Romanized transliterations (NEVER write Hindi or Gujarati speech in English Latin alphabet, e.g. NEVER output 'Kya chal raha hai', 'kem cho', 'majama'). Always output the authentic native script of the spoken language.\n"
            "3. Clean up stutters while preserving 100% of spoken words and technical terms."
        )

    # Case 3: Specific target languages selected (e.g., 1 to 10 languages like Gujarati, German, Marathi, etc.)
    resolved_langs: List[LanguageItem] = []
    for item in selected_languages:
        lang_obj = get_language_by_name(item) or get_language_by_code(item)
        if lang_obj:
            resolved_langs.append(lang_obj)
        elif item:
            resolved_langs.append(LanguageItem(
                code=item.lower()[:3],
                name=item,
                native_name=item,
                region="Custom",
                flag="🌐",
                script="Standard"
            ))

    if not resolved_langs:
        return ""

    lang_descriptions = []
    has_marathi = any(l.name.lower() == "marathi" for l in resolved_langs)
    has_hindi = any(l.name.lower() == "hindi" for l in resolved_langs)
    has_gujarati = any(l.name.lower() == "gujarati" for l in resolved_langs)
    has_german = any(l.name.lower() == "german" for l in resolved_langs)
    has_spanish = any(l.name.lower() in ("spanish", "spanish (mexican)") for l in resolved_langs)
    has_italian = any(l.name.lower() == "italian" for l in resolved_langs)

    for l in resolved_langs:
        desc = f"• {l.name} ({l.native_name}) [Code: {l.code}, Script: {l.script}]"
        if l.sample_hints:
            desc += f" — Common Markers: {l.sample_hints}"
        lang_descriptions.append(desc)

    instructions = [
        "\n\n[ACTIVE SPOKEN LANGUAGES CONSTRAINT - STRICT SELECTION ENFORCEMENT]:",
        "The user has explicitly authorized ONLY the following active spoken language(s):",
        "\n".join(lang_descriptions),
        "\nCRITICAL SELECTION ENFORCEMENT RULES:",
        "1. STRICT AUTHORIZED OUTPUT: Output is permitted ONLY in the authorized language(s) listed above.",
        "2. AUTHENTIC NATIVE SCRIPT: When the speaker speaks in an authorized language, transcribe 100% faithfully into its authentic native script (e.g. Gujarati script for Gujarati, Devanagari for Marathi/Hindi, German with umlauts, Spanish with punctuation ¿/¡, Italian with proper grammar).",
        "3. UNSELECTED LANGUAGES TRANSLATION: If the speaker speaks in any language NOT in the authorized list above, do NOT output in that unselected language's script. Accurately translate the spoken thoughts into English.",
        "4. ABSOLUTE PROHIBITION ON ROMANIZED TRANSLITERATION: Under NO circumstances should you output phonetic Romanized transliterations (e.g. NEVER write 'majama', 'kem cho', 'kya chal raha hai'). Either transcribe in authentic native script if authorized, or translate into proper English words.",
    ]

    # Specific phonetic disambiguation for Marathi vs Hindi
    if has_marathi and not has_hindi:
        instructions.append(
            "5. MARATHI AUTHORIZED / HINDI EXCLUDED: The user selected Marathi, but did NOT select Hindi. "
            "If the speaker speaks Marathi, transcribe in authentic Marathi Devanagari ('आहे', 'नाही', 'करतो', 'झाले', 'कसे आहात'). "
            "If the speaker speaks Hindi, Hindi is UNSELECTED: translate it into English."
        )
    elif has_hindi and not has_marathi:
        instructions.append(
            "5. HINDI AUTHORIZED / MARATHI EXCLUDED: The user selected Hindi, but did NOT select Marathi. "
            "If the speaker speaks Hindi, transcribe in authentic Hindi Devanagari ('है', 'नहीं', 'कर रहा है', 'कैसे हैं'). "
            "If the speaker speaks Marathi, Marathi is UNSELECTED: translate it into English."
        )
    elif has_marathi and has_hindi:
        instructions.append(
            "5. BOTH MARATHI & HINDI AUTHORIZED: Distinguish Marathi (मराठी) and Hindi (हिन्दी) grammar carefully. "
            "Transcribe Marathi speech with Marathi vocabulary ('आहे', 'नाही', 'करतो') and Hindi speech with Hindi vocabulary ('है', 'नहीं', 'करता')."
        )

    instructions.append("6. TECHNICAL JARGON & CODE-SWITCHING: When regional speech is mixed with English technical terms ('database', 'localhost', 'dataset', 'API', 'code'), preserve the English technical terms in Latin script.")
    instructions.append("7. Eliminate verbal stutters and pauses while preserving 100% of the authentic spoken content and logic.")

    return "\n".join(instructions)
