"""Which language a text is written in, found on this server (A.238).

``language_of(text)`` answers with a locale ("cs-CZ") or None when the
text does not say it clearly ("OK.", a name, a language not listed here).
The caller then looks at more text; it never gets a guess dressed up as an
answer.

Two steps, no model and no package:

1. The script. Japanese, Korean, Thai, Greek and others are known by their
   letters alone.
2. For the Latin, Cyrillic and Arabic alphabets, which many languages
   share: how many of the text's words are among a language's most frequent
   ones (_WORDS), and whether its marked letters belong to that language
   (_LETTERS): "ř" is Czech only, "ľ" Slovak only.

INTRODUCED HEURISTICS: the word lists, the points and the distance the best
language must have from the next one (see _by_words). What they reach on
paragraphs in 33 languages is in docs/SPEECH-AZURE.md.

Nothing here logs, stores or sends the text.
"""
import re
from functools import lru_cache

# As much of a text as is looked at: more says nothing new.
SAMPLE_CHARS = 20_000

_NAMES = {
    "en": "en-US", "cs": "cs-CZ", "sk": "sk-SK", "pl": "pl-PL",
    "de": "de-DE", "nl": "nl-NL", "fr": "fr-FR", "es": "es-ES",
    "pt": "pt-BR", "it": "it-IT", "ro": "ro-RO", "ca": "ca-ES",
    "hu": "hu-HU", "tr": "tr-TR", "sv": "sv-SE", "da": "da-DK",
    "nb": "nb-NO", "fi": "fi-FI", "hr": "hr-HR", "sl": "sl-SI",
    "et": "et-EE", "lv": "lv-LV", "lt": "lt-LT", "id": "id-ID",
    "vi": "vi-VN",
    "ru": "ru-RU", "uk": "uk-UA", "bg": "bg-BG", "sr": "sr-RS",
    "mk": "mk-MK", "kk": "kk-KZ",
    "ar": "ar-EG", "fa": "fa-IR", "ur": "ur-PK", "ps": "ps-AF",
    "ja": "ja-JP", "ko": "ko-KR", "zh": "zh-CN", "zh-tw": "zh-TW",
    "zh-hk": "zh-HK", "hi": "hi-IN", "ne": "ne-NP", "th": "th-TH",
    "lo": "lo-LA", "km": "km-KH", "my": "my-MM", "he": "he-IL",
    "el": "el-GR", "ka": "ka-GE", "hy": "hy-AM", "bn": "bn-IN",
    "ta": "ta-IN", "te": "te-IN", "kn": "kn-IN", "ml": "ml-IN",
    "si": "si-LK", "am": "am-ET",
}
LOCALES = frozenset(_NAMES.values())

# ── 1. The script ───────────────────────────────────────────────────────

# (script, its letters, how many Latin letters one of them is worth when
# two scripts stand in one text: a Chinese character is about a syllable).
_SCRIPTS = tuple((name, re.compile(f"[{chars}]"), worth) for
                 name, chars, worth in (
    ("latin", "A-Za-z\u00aa\u00ba\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u024f"
              "\u1e00-\u1eff", 1),
    ("cyrillic", "\u0400-\u052f", 1),
    ("arabic", "\u0620-\u064a\u066e-\u06d3\u06d5\u06fa-\u06ff\u0750-\u077f"
               "\ufb50-\ufdff\ufe70-\ufefc", 1.5),
    ("han", "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0003ffff",
     3),
    ("kana", "\u3041-\u3096\u30a1-\u30fa\u31f0-\u31ff\uff66-\uff9d", 2),
    ("hangul", "\uac00-\ud7a3\u1100-\u11ff\u3131-\u318e", 2.5),
    ("devanagari", "\u0904-\u0939\u0958-\u0961", 1.5),
    ("el", "\u0370-\u03ff\u1f00-\u1fff", 1),
    ("he", "\u05d0-\u05ea", 1),
    ("th", "\u0e01-\u0e30\u0e40-\u0e46", 1),
    ("lo", "\u0e81-\u0eb0\u0ec0-\u0ec6", 1),
    ("km", "\u1780-\u17b3", 1.5),
    ("my", "\u1000-\u102a", 1.5),
    ("ka", "\u10a0-\u10ff", 1),
    ("hy", "\u0531-\u0587", 1),
    ("bn", "\u0985-\u09b9\u09dc-\u09e1", 1.5),
    ("ta", "\u0b85-\u0bb9", 1.5),
    ("te", "\u0c05-\u0c39", 1.5),
    ("kn", "\u0c85-\u0cb9", 1.5),
    ("ml", "\u0d05-\u0d39", 1.5),
    ("si", "\u0d85-\u0dc6", 1.5),
    ("am", "\u1200-\u135a", 2),
    # Written like the ones above but in no list here (Gujarati, Punjabi,
    # Tibetan, Odia): known not to be Latin, and no more.
    ("other", "\u0a05-\u0b61\u0f40-\u0f6c", 1.5),
))

# Characters written differently in the simplified and the traditional
# script, among the most frequent ones, and those only Cantonese uses.
_SIMPLIFIED = re.compile("[们这个为说时来对会还没过后问开见觉话让给从里边东样"
                         "现发经实学点进动长头写听读语谢认识应该爱难欢乐传产"
                         "与资类检拥号务户装买卖钱车门书画国电网权订阅设备讯"
                         "关总结]")
_TRADITIONAL = re.compile("[們這個為說時來對會還沒過後問開見覺話讓給從裡邊東樣"
                          "現發經實學點進動長頭寫聽讀語謝認識應該愛難歡樂傳產"
                          "與資類檢擁號務戶裝買賣錢車門書畫國電網權訂閱設備訊"
                          "關總結]")
_CANTONESE = re.compile("[嘅係唔咗哋喺嚟冇啲嗰咁喇]")

# ── 2. Frequent words and marked letters ────────────────────────────────

_WORDS = {
    "en": "the of and to in is you that it for was on are as with they be "
          "at this have from or had by but not what all were we when your "
          "can there an which their if do will how about up out them then "
          "she he so would like him has more could no my than been who "
          "its now did get me i'm it's don't you're that's just some "
          "something because into where after before here feel want know "
          "today i'll i've i'd we're they're isn't sounds sound good "
          "thanks thank yes okay sure got great hear really think maybe "
          "going day time very still back way much any well see make made "
          "let's yourself myself doing being though while every other "
          "those these over does",
    "cs": "a že se je na to v s z do i o k jsem jsi jste jsme není nejsem "
          "co jak ale když už nebo jako být byl byla bylo byli ti tě si "
          "tak pro za po od až které který která kde proč protože jen "
          "jenom ještě také taky může můžeš můžete mám máš má máte by "
          "bych bys mě mně mi můj tvůj svůj své svou tím tom toho tomu "
          "tady teď něco nic všechno velmi více při před jeho její jejich "
          "ho ji ve ze ke nad pod mezi aby pokud však než dnes den vás "
          "vám vaše ano ne děkuji dobře já ty ses sis tobě chci chceš "
          "cítíš myslím víš vím dál zase třeba trochu zítra včera možná "
          "asi hodně moc opravdu potom pak pořád někdy někdo nikdy "
          "vždycky rozumím jasně díky prosím jaké jaký jaká spíš tohle "
          "toto ten ta jestli nebyl nebylo chtěl chtěla šel šla jsou zní "
          "jakoby kolem",
    "sk": "a že sa je na to v s z do i o k som si ste sme nie čo ako ale "
          "keď už alebo byť bol bola bolo boli ti ťa tak pre za po od až "
          "ktoré ktorý ktorá kde prečo pretože len iba ešte aj môže môžeš "
          "môžete mám máš má máte by ma mne mi môj tvoj svoj svoje svoju "
          "tým tom toho tomu tu teraz niečo nič všetko veľmi viac pri "
          "pred jeho jej ich ho ju vo zo ku nad pod medzi aby ak však než "
          "dnes deň vás vám vaše áno ďakujem dobre lebo sú ja ty teba "
          "tebe chcem chceš cítiš myslím vieš viem ďalej zase trochu "
          "zajtra včera možno asi veľa naozaj potom stále niekedy niekto "
          "nikdy vždy rozumiem jasné vďaka prosím aké aký aká skôr toto "
          "tá ten tie ktorých či nebol nebolo chcel chcela šiel šla znie "
          "akoby popri okolo",
    "pl": "i w na z do nie się że to jest o a jak co ale po za od tak czy "
          "dla ja ty mnie ci cię mi już tylko jego jej ich był była było "
          "są być może ma mam masz przez przy gdy kiedy bo więc jeszcze "
          "też ten ta te tego tej tym który która które oraz lub aby "
          "jeśli nawet bardzo wszystko coś nic gdzie ze we pan moje swoje "
          "dziś twoje możesz",
    "de": "der die und in den von zu das mit sich des auf für ist im dem "
          "nicht ein eine als auch es an werden aus er hat dass sie nach "
          "wird bei einer um am sind noch wie einem über einen so zum war "
          "haben nur oder aber vor zur bis mehr durch man sein wurde ich "
          "du wir ihr mir dir mich dich was wenn kann schon hier heute "
          "dein deine mein meine ihre ihnen etwas immer gut danke ja nein "
          "morgen vielleicht wirklich weil also dann diese dieser dieses "
          "habe hast bist bin klar alles klingt",
    "nl": "de en van het een in is dat op te zijn met voor niet aan er om "
          "ook als dan maar bij nog uit wat door over ze zich hij ik je "
          "jij jou jouw mij mijn we wij hebben heeft had was waren worden "
          "wordt naar deze dit die of zo geen kan kun kunt meer al heel "
          "iets waar hoe omdat want toen nu vandaag uw u",
    "fr": "le la les de des du et à un une en est que qui dans pour pas "
          "sur ce il elle je tu vous nous on ne au aux avec se sa son ses "
          "plus par mais ou où tout comme cette ces être été fait sont "
          "ont avoir peut si leur leurs votre vos notre ton ta tes mon ma "
          "mes moi toi lui y bien même encore très aussi quand rien c'est "
          "j'ai d'un d'une n'est qu'il cela ça",
    "es": "el la de que y en un ser se no por con su para como estar le "
          "lo todo pero más hacer o poder este ir otro ese si me ya ver "
          "porque dar cuando él muy sin vez mucho saber qué sobre mi "
          "alguno mismo yo también hasta los las una al del es son está "
          "están fue ha han he tu tus sus te nos usted algo nada donde "
          "aquí hoy eso esto esta cómo sí",
    "pt": "o a de que e do da em um para com não uma os no se na por mais "
          "as dos como mas ao ele das seu sua ou quando muito nos já eu "
          "também só pelo pela até isso ela entre era depois sem mesmo "
          "aos ter seus quem nas me esse eles está você tinha foi essa "
          "num nem suas meu minha às têm numa pelos teu tua são ser há "
          "estou algo nada onde aqui hoje isto",
    "it": "di e il la che è a un per in una non sono con si le i da ma "
          "come lo al nel del della dei delle alla gli ho hai ha hanno "
          "questo questa più anche se mi ti ci io tu lui lei noi voi loro "
          "mio tuo suo sua era stato essere fare quando dove perché cosa "
          "molto solo poi già ancora tutto qualcosa niente qui oggi c'è "
          "dal dalla sul sulla così",
    "ro": "și în de la a cu că pe nu este un o să din mai pentru care se "
          "ce sunt au fost sau dar ca le al ale lui ei el ea eu tu îmi "
          "îți mă te ne am ai are acest această după când unde cum doar "
          "foarte tot toate ceva nimic aici astăzi azi dacă prin fi poate "
          "poți tău ta meu mea",
    "ca": "de la que i el en a un les per una amb no és els es del al si "
          "més com però ha són va o aquest aquesta quan on què jo tu em "
          "et ens us hi ho li seva seu teva teu meva meu molt també fins "
          "perquè tot cal pot sense sobre res alguna dels aquí avui",
    "hu": "a az és hogy nem is egy ez van volt meg de ha csak már mint "
          "azt ezt el még mert én te ő mi ti ők vagy vagyok lesz lehet "
          "kell sem majd most itt ott ami aki amikor ahol mit miért "
          "nagyon minden valami semmi után előtt között alatt neked nekem "
          "engem téged ma igen jó lett",
    "tr": "ve bir bu da de için ile çok ne o ben sen biz siz ama gibi "
          "daha var yok mi mı mu mü ki en kadar sonra önce olarak olan "
          "oldu değil her şey şu ya bana sana beni seni bunu onu nasıl "
          "neden çünkü şimdi bugün burada veya eğer hiç bile olduğu "
          "tarafından senin benim",
    "sv": "och i att det som en på är av för med den till inte om ett har "
          "de du jag vi så var men sig kan ska när hur vad från eller mer "
          "mycket man min din sin mig dig honom henne oss er där här nu "
          "bara också efter innan något någon inget alla blir blev varför "
          "eftersom idag ditt mitt vill några utan själv skulle kunde "
          "alltid kanske göra gör använda få får ut upp tillbaka genom "
          "denna detta dessa vår våra deras vilka än dem",
    "da": "og i at det som en på er af for med den til ikke om et har de "
          "du jeg vi så var men sig kan skal når hvordan hvad fra eller "
          "mere meget man min din sin mig dig ham hende os der her nu kun "
          "også efter før noget nogen intet alle bliver blev hvorfor "
          "fordi dag dit mit vil være blive nogle uden selv hvis kunne "
          "skulle altid måske gøre gør bruge bruger få får sådan ud op "
          "tilbage gennem denne dette disse vores jeres deres hvilke end",
    "nb": "og i at det som en på er av for med den til ikke om et har de "
          "du jeg vi så var men seg kan skal når hvordan hva fra eller "
          "mer mye man min din sin meg deg ham henne oss der her nå bare "
          "også etter før noe noen ingenting alle blir ble hvorfor fordi "
          "dag ditt mitt vil være bli uten selv hvis kunne skulle alltid "
          "kanskje gjøre gjør bruke bruker få får slik ut opp tilbake "
          "gjennom denne dette disse vår våre deres hvilke enn",
    "fi": "ja on ei se että hän oli en ole mutta kun niin kuin olla ovat "
          "minä sinä me te he mitä mikä missä miksi miten joka jos tai "
          "myös vain nyt sitten tämä tämän sen sitä siitä minun sinun "
          "minua sinua olet olen voi voit jo vielä kanssa koska enemmän "
          "hyvin kaikki jotain mitään tänään sekä voidaan kuten jotta "
          "jotka näiden näitä niitä niiden tätä ennen jälkeen ehkä oikein "
          "todella olemme olisi pitää täytyy sinulle minulle",
    "hr": "i je u se na da za od s su ne to što kao ali bi iz o po sam si "
          "smo ste ili nije biti bio bila bilo koji koja koje kako kada "
          "gdje zašto jer samo još više vrlo sve nešto ništa ovdje danas "
          "svoj svoje moj tvoj mi ti ga ju mu ako nakon prije između te "
          "će ću ćeš može možete vaš vaše vam vas ovaj ova ovo ove tih "
          "toga taj ima bez nisam nisi zato možda",
    "sl": "in je v na se da za so ne ki pa z s od do po kot ali bi sem si "
          "smo ste ni biti bil bila bilo kako kaj ko kdaj kje zakaj ker "
          "samo še več zelo vse nekaj nič tukaj danes svoj svoje moj tvoj "
          "mi ti ga jo mu če pred med iz tudi lahko bo bodo ta to kadar "
          "vaše vaš vam vas teh tega temu ter zato sicer nisem nisi",
    "et": "ja on ei et see ta oli ma sa me te nad kui aga ka või kes mis "
          "kus miks kuidas mida oma ning selle seda siis nii veel juba "
          "ainult väga kõik midagi siin täna minu sinu mind sind olen "
          "oled olla olnud saab pärast enne koos sest võib",
    "lv": "un ir no uz ar par ka kas bet es tu mēs jūs viņš viņa tas tā "
          "to nav bija būt kā kad kur kāpēc jo tikai vēl arī ļoti viss "
          "kaut nekas šeit šodien mans tavs savu lai pēc pirms vai var "
          "tev man jau šo",
    "lt": "ir yra į iš su kad kaip bet aš tu mes jūs jis ji tai to ne "
          "nėra buvo būti kas kur kodėl nes tik dar taip pat labai viskas "
          "kažkas niekas čia šiandien mano tavo savo po prieš ar gali tau "
          "man jau už apie per",
    "id": "yang dan di itu dengan untuk tidak ini dari dalam akan pada "
          "juga saya ke karena tersebut bisa ada mereka lebih kata tahun "
          "sudah atau saat oleh menjadi orang ia telah adalah seperti "
          "kami kamu anda kita aku dia apa bagaimana mengapa kapan mana "
          "hanya masih sangat semua sesuatu sini hari jika agar",
    "vi": "và của là không có được cho một trong đã với này người những "
          "các để khi đến tôi bạn anh em chúng ta mình nó cũng như nhưng "
          "vì nếu thì rằng ở từ về ra vào lại sẽ đang rất nhiều gì sao "
          "đâu nào chỉ còn hơn tất cả hôm nay đây đó việc",
    "ru": "и в не на я что он с как это а то все она так его но да ты к у "
          "же вы за бы по только ее мне было вот от меня еще ещё нет о из "
          "ему теперь когда даже ну вдруг ли если уже или ни быть был "
          "него до вас опять уж вам ведь там потом себя ничего ей может "
          "они тут где есть надо для мы тебя их чем была сам чтоб без "
          "будто чего раз тоже себе под будет тогда кто этот который "
          "очень твой мой сегодня чтобы также при этого этой эти эта "
          "которые которая вами ваш ваша ваше ваших могут почему поэтому "
          "потому просто хочу хочешь думаю сейчас завтра вчера",
    "uk": "і в не на я що він з як це а то все вона так його але та ти до "
          "у ж ви за б по тільки її мені було від мене ще ні про із йому "
          "тепер коли навіть якщо вже або бути був там потім себе нічого "
          "їй може вони тут де є треба для ми тебе їх ніж була без також "
          "буде тоді хто цей який дуже твій мій сьогодні щоб й",
    "bg": "и в не на аз че той с как това а то все тя така но да ти към у "
          "ще вие за бих по само я ми беше ето от мен няма о из му сега "
          "когато дори ли ако вече или бъде бил до вас вам там после себе "
          "си нищо може те тук къде има трябва ние теб ги без също кой "
          "този който много твоят моят днес е са със защото какво",
    "sr": "и у не на ја да он с као то а све она тако али ти к већ ви за "
          "би по само је ми било ево од мене нема о из му сада када чак "
          "ли ако или бити био до вас вам тамо после себе се ништа може "
          "они овде где има треба тебе их без такође ће ко овај који "
          "веома твој мој данас су са зато шта што сам си",
    "mk": "и во не на јас дека тој со како тоа а се таа така но да ти кон "
          "веќе вие за би по само ја ми беше еве од мене нема о му сега "
          "кога дури ли ако или биде бил до вас вам таму потоа себе ништо "
          "може тие тука каде има треба ние тебе ги без исто ќе кој овој "
          "многу твојот мојот денес е сум си",
    "kk": "және бұл мен сен ол біз сіз олар бір үшін емес деп бар жоқ да "
          "де ма ме өте көп қалай неге қашан қайда енді бүгін осы сол "
          "болды болып болады керек ғана тағы менің сенің оның бірақ",
    "ar": "في من على أن إلى هذا هذه التي الذي عن مع كان لا ما هو هي كل "
          "بعد قبل أو ثم قد لم لن إذا كانت بين حتى عند أنا أنت نحن لك لي "
          "ذلك أي كما لكن غير اليوم شيء كيف لماذا أين يمكن يمكنك",
    "fa": "و در به از که این را با است برای آن یک خود تا کرد بر هم نیز می "
          "شده ها های اما یا شما من تو ما او اگر هر بود شد چه چرا کجا "
          "امروز همه چیزی خیلی باید دارد کنید نمی",
    "ur": "کے کی میں ہے اور سے کا کو اس کہ پر نے ہیں یہ وہ بھی ایک تھا "
          "تھی تھے نہیں ہو کر تو جو اپنے آپ ہم میرے تم کیا کیوں کہاں آج "
          "بہت سب کچھ لیے ہی یا اگر",
    "ps": "د په او چې له کې دی ده نه هم سره یو دا تر ته به وي پر خپل دغه "
          "زه موږ تاسو هغه شي کړي څه ولې چیرته نن ډېر ټول که",
}

# The letters outside a-z (or outside the common part of its alphabet)
# that each language writes with.
_LETTERS = {
    "en": "éï", "cs": "áčďéěíňóřšťúůýž", "sk": "áäčďéíĺľňóôŕšťúýž",
    "pl": "ąćęłńóśźż", "de": "äöüß", "nl": "éëïóèö",
    "fr": "àâæçéèêëîïôœùûüÿ", "es": "áéíñóúü", "pt": "áàâãçéêíóôõú",
    "it": "àèéìòù", "ro": "ăâîșşțţ", "ca": "àçèéíïòóúü·",
    "hu": "áéíóöőúüű", "tr": "çğıöşüâî", "sv": "åäöé", "da": "æøåé",
    "nb": "æøåé", "fi": "äöå", "hr": "čćđšž", "sl": "čšž", "et": "äõöüšž",
    "lv": "āčēģīķļņšūž", "lt": "ąčęėįšųūž", "id": "é",
    "vi": "ăâđêôơưàảãáạằẳẵắặầẩẫấậèẻẽéẹềểễếệìỉĩíịòỏõóọồổỗốộờởỡớợùủũúụ"
          "ừửữứựỳỷỹýỵ",
    "ru": "ёщъыэ", "uk": "ґєіїщ", "bg": "щъ", "sr": "ђјљњћџ",
    "mk": "ѓѕјљњќџ", "kk": "ёщъыэәғқңөұүһі",
    "ar": "أإآةىكيؤئء", "fa": "آپچژکگیئؤء", "ur": "آٹپچڈڑژکگںہھیےئؤء",
    "ps": "آټپچځڅډړږښکګڼیېۍئ",
}
_GROUPS = {
    "latin": tuple("en cs sk pl de nl fr es pt it ro ca hu tr sv da nb fi hr "
                   "sl et lv lt id vi".split()),
    "cyrillic": tuple("ru uk bg sr mk kk".split()),
    "arabic": tuple("ar fa ur ps".split()),
}
_COMMON = {
    "latin": frozenset("abcdefghijklmnopqrstuvwxyz'"),
    "cyrillic": frozenset("абвгдежзийклмнопрстуфхцчшьюя'"),
    "arabic": frozenset("ابتثجحخدذرزسشصضطظعغفقلمنهو"),
}
_WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")

# INTRODUCED HEURISTICS. A frequent word gives its language one point; a
# word with marked letters gives POINT_LETTERS to a language that writes
# with all of them and takes one from each that doesn't. A word with a
# capital letter can be a name from anywhere: half of that. The best
# language is the answer with a point and a half, a point more than the
# next one and, in a longer text, one more for every 50 words.
POINT_LETTERS = 0.5
LEAST_POINTS = 1.5
LEAST_AHEAD = 1.0
AHEAD_PER_WORD = 0.02
# Written Danish and Norwegian share most words: either is a better answer
# than none, so only the language behind both has to be far off.
_ALIKE = {"da", "nb"}
# A text of one language may hold words in another script (names, terms).
LEAST_SHARE_OF_SCRIPT = 0.5


@lru_cache(maxsize=None)
def _index(script):
    """{word: the languages of *script* it is frequent in}."""
    index = {}
    for language in _GROUPS[script]:
        for word in set(_WORDS[language].split()):
            index[word] = index.get(word, ()) + (language,)
    return index


def _by_words(text, script):
    index, common = _index(script), _COMMON[script]
    languages = _GROUPS[script]
    points = dict.fromkeys(languages, 0.0)
    words = 0
    for match in _WORD.finditer(text):
        written = match.group(0)
        word = written.lower().replace("’", "'")
        words += 1
        for language in index.get(word, ()):
            points[language] += 1
        marked = set(word) - common
        if marked:
            weight = 1.0 if written[:1] == word[:1] else 0.5
            for language in languages:
                fits = marked <= _LETTER_SETS[language]
                points[language] += weight * (POINT_LETTERS if fits else -1)
    best, second, third = sorted(
        languages, key=points.get, reverse=True)[:3]
    if {best, second} == _ALIKE and points[best] > points[second]:
        second = third
    ahead = points[best] - points[second]
    if (points[best] >= LEAST_POINTS
            and ahead >= max(LEAST_AHEAD, words * AHEAD_PER_WORD)):
        return best
    return None


_LETTER_SETS = {language: frozenset(letters)
                for language, letters in _LETTERS.items()}

# Words that tell Nepali and Marathi from Hindi, in the same script.
_DEVANAGARI = {
    "hi": frozenset("है हैं और में के की का को से यह नहीं आप भी पर जो या "
                    "मैं हो था थी करें करने लिए अपने".split()),
    "ne": frozenset("छ छन् हुन्छ र मा पनि गर्न यो तपाईं हो को ले लाई "
                    "छैन गर्नुहोस्".split()),
    "mr": frozenset("आहे आहेत आणि मी तू नाही हे मला च्या करा तुमच्या "
                    "साठी".split()),
}


def _devanagari(text):
    # Its vowel signs are no word characters for "re": cut at spaces.
    words = re.split(r"[\s।,.!?:;\"'()–—-]+", text)
    found = {name: sum(word in frequent for word in words)
             for name, frequent in _DEVANAGARI.items()}
    best = max(found, key=found.get)
    # Marathi is no language of LOCALES.
    return None if best == "mr" and found[best] else best


def _chinese(text):
    if len(_CANTONESE.findall(text)) >= 2:
        return "zh-hk"
    traditional = len(_TRADITIONAL.findall(text))
    return "zh-tw" if traditional > len(_SIMPLIFIED.findall(text)) else "zh"


def language_of(text):
    """The locale *text* is written in, or None when it does not say it
    clearly."""
    text = (text or "")[:SAMPLE_CHARS]
    found = {name: worth * len(pattern.findall(text))
             for name, pattern, worth in _SCRIPTS}
    # Japanese mixes kana with Chinese characters, Korean with a few.
    if found["kana"] > found["han"] * 0.05:
        found["ja"] = found["kana"] + found["han"]
        found["han"] = 0
    elif found["hangul"] > found["han"]:
        found["hangul"] += found["han"]
        found["han"] = 0
    found.pop("kana")
    script = max(found, key=found.get)
    letters = sum(found.values())
    if not letters or found[script] < letters * LEAST_SHARE_OF_SCRIPT:
        return None
    if script in _GROUPS:
        language = _by_words(text, script)
    elif script == "han":
        language = _chinese(text)
    elif script == "devanagari":
        language = _devanagari(text)
    else:
        language = {"hangul": "ko", "other": None}.get(script, script)
    return _NAMES[language] if language else None
