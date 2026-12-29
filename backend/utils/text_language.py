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

INTRODUCED HEURISTICS: the word lists, the points, the distance the best
language must have from the next one and the least share of its words (see
_by_words). In doubt the answer is None: a voice told a wrong language makes
the whole text unintelligible. What they reach, and which languages are still
taken for another, is in docs/SPEECH-AZURE.md.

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
    "vi": "vi-VN", "gl": "gl-ES", "ms": "ms-MY", "af": "af-ZA",
    "ga": "ga-IE", "fil": "fil-PH", "cy": "cy-GB",
    "ru": "ru-RU", "uk": "uk-UA", "bg": "bg-BG", "sr": "sr-RS",
    "mk": "mk-MK", "kk": "kk-KZ", "mn": "mn-MN",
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
    "en": "i a am the of and to in is you that it for was on are as with "
          "they be at this have from or had by but not what all were we "
          "when your can there an which their if do will how about up "
          "out them then she he so would like him has more could no my "
          "than been who its now did get me i'm it's don't you're that's "
          "just some something because into where after before here feel "
          "want know today i'll i've i'd we're they're isn't sounds "
          "sound good thanks thank yes okay sure got great hear really "
          "think maybe going day time very still back way much any well "
          "see make made let's yourself myself doing being though while "
          "every other those these over does come go take may also end "
          "most mind word plus per pro us min ten sense care man men "
          "door met net son hi ai",
    "cs": "a že se je na to v s z do i o k jsem jsi jste jsme není "
          "nejsem co jak ale když už nebo jako být byl byla bylo byli ti "
          "tě si tak pro za po od až které který která kde proč protože "
          "jen jenom ještě také taky může můžeš můžete mám máš má máte "
          "by bych bys mě mně mi můj tvůj svůj své svou tím tom toho "
          "tomu tady teď něco nic všechno velmi více při před jeho její "
          "jejich ho ji ve ze ke nad pod mezi aby pokud však než dnes "
          "den vás vám vaše ano ne děkuji dobře já ty ses sis tobě chci "
          "chceš cítíš myslím víš vím dál zase třeba trochu zítra včera "
          "možná asi hodně moc opravdu potom pak pořád někdy někdo nikdy "
          "vždycky rozumím jasně díky prosím jaké jaký jaká spíš tohle "
          "toto ten ta jestli nebyl nebylo chtěl chtěla šel šla jsou zní "
          "jakoby kolem li u bez jej vždy stále sem svoje bod no tu či "
          "moje tebe mu plus ní zato sama",
    "sk": "a že sa je na to v s z do i o k som si ste sme nie čo ako ale "
          "keď už alebo byť bol bola bolo boli ti ťa tak pre za po od až "
          "ktoré ktorý ktorá kde prečo pretože len iba ešte aj môže "
          "môžeš môžete mám máš má máte by ma mne mi môj tvoj svoj svoje "
          "svoju tým tom toho tomu tu teraz niečo nič všetko veľmi viac "
          "pri pred jeho jej ich ho ju vo zo ku nad pod medzi aby ak "
          "však než dnes deň vás vám vaše áno ďakujem dobre lebo sú ja "
          "ty teba tebe chcem chceš cítiš myslím vieš viem ďalej zase "
          "trochu zajtra včera možno asi veľa naozaj potom stále niekedy "
          "niekto nikdy vždy rozumiem jasné vďaka prosím aké aký aká "
          "skôr toto tá ten tie ktorých či nebol nebolo chcel chcela "
          "šiel šla znie akoby popri okolo so bez u sem bod no mu moje "
          "plus zato sama",
    "pl": "i w na z do nie się że to jest o a jak co ale po za od tak "
          "czy dla ja ty mnie ci cię mi już tylko jego jej ich był była "
          "było są być może ma mam masz przez przy gdy kiedy bo więc "
          "jeszcze też ten ta te tego tej tym który która które oraz lub "
          "aby jeśli nawet bardzo wszystko coś nic gdzie ze we pan moje "
          "swoje dziś twoje możesz jako teraz go je dalej nad pod tu u "
          "im sen bez on dom temu ile",
    "de": "der die und in den von zu das mit sich des auf für ist im dem "
          "nicht ein eine als auch es an werden aus er hat dass sie nach "
          "wird bei einer um am sind noch wie einem über einen so zum "
          "war haben nur oder aber vor zur bis mehr durch man sein wurde "
          "ich du wir ihr mir dir mich dich was wenn kann schon hier "
          "heute dein deine mein meine ihre ihnen etwas immer gut danke "
          "ja nein morgen vielleicht wirklich weil also dann diese "
          "dieser dieses habe hast bist bin klar alles klingt alle "
          "andere neu ort will waren worden da nun nie her all los je "
          "lang plus",
    "nl": "de en van het een in is dat op te zijn met voor niet aan er "
          "om ook als dan maar bij nog uit wat door over ze zich hij ik "
          "je jij jou jouw mij mijn we wij hebben heeft had was waren "
          "worden wordt naar deze dit die of zo geen kan kun kunt meer "
          "al heel iets waar hoe omdat want toen nu vandaag uw u hun "
          "haar hem toch wel niets alle andere moet moeten wil willen "
          "zal zullen tot tussen na onder goed gaan ben bent veel zonder "
          "alleen dus weer steeds toe nou ga hier pas wanneer af dag ter "
          "wie per ten morgen alles los lang me back up out time",
    "fr": "le la les de des du et à un une en est que qui dans pour pas "
          "sur ce il elle je tu vous nous on ne au aux avec se sa son "
          "ses plus par mais ou où tout comme cette ces être été fait "
          "sont ont avoir peut si leur leurs votre vos notre ton ta tes "
          "mon ma mes moi toi lui y bien même encore très aussi quand "
          "rien c'est j'ai d'un d'une n'est qu'il cela ça a non as hier "
          "entre ci me va là te met",
    "es": "el la de que y en un ser se no por con su para como estar le "
          "lo todo pero más hacer o poder este ir otro ese si me ya ver "
          "porque dar cuando él muy sin vez mucho saber qué sobre mi "
          "alguno mismo yo también hasta los las una al del es son está "
          "están fue ha han he tu tus sus te nos usted algo nada donde "
          "aquí hoy eso esto esta cómo sí a puede pueden cada entre "
          "desde solo sólo tiene tengo ahora así otra ni les nuestro "
          "nuestra era estoy eres quiero siento después antes siempre "
          "nunca bien dos ti va ve vas sal tú mes mis di has e da dan "
          "van",
    "pt": "o a de que e do da em um para com não uma os no se na por "
          "mais as dos como mas ao ele das seu sua ou quando muito nos "
          "já eu também só pelo pela até isso ela entre era depois sem "
          "mesmo aos ter seus quem nas me esse eles está você tinha foi "
          "essa num nem suas meu minha às têm numa pelos teu tua são ser "
          "há estou algo nada onde aqui hoje isto este esta pode podem "
          "cada outro outra ainda fazer agora assim então vai vou tenho "
          "quero sinto obrigado porque qualquer deve antes sempre nunca "
          "bem sobre ti vós todo saiba é à ver dia vez estar som ir ano "
          "te tom saber",
    "it": "di e il la che è a un per in una non sono con si le i da ma "
          "come lo al nel del della dei delle alla gli ho hai ha hanno "
          "questo questa più anche se mi ti ci io tu lui lei noi voi "
          "loro mio tuo suo sua era stato essere fare quando dove perché "
          "cosa molto solo poi già ancora tutto qualcosa niente qui oggi "
          "c'è dal dalla sul sulla così su o tua deve vai alle sempre va "
          "ne mai te ai chi ce",
    "ro": "și în de la a cu că pe nu este un o să din mai pentru care se "
          "ce sunt au fost sau dar ca le al ale lui ei el ea eu tu îmi "
          "îți mă te ne am ai are acest această după când unde cum doar "
          "foarte tot toate ceva nimic aici astăzi azi dacă prin fi "
          "poate poți tău ta meu mea va vor pot nou ar e jos sus noi una "
          "dat voi sa da mi i dans era",
    "ca": "de la que i el en a un les per una amb no és els es del al si "
          "més com però ha són va o aquest aquesta quan on què jo tu em "
          "et ens us hi ho li seva seu teva teu meva meu molt també fins "
          "perquè tot cal pot sense sobre res alguna dels aquí avui",
    "hu": "a az és hogy nem is egy ez van volt meg de ha csak már mint "
          "azt ezt el még mert én te ő mi ti ők vagy vagyok lesz lehet "
          "kell sem majd most itt ott ami aki amikor ahol mit miért "
          "nagyon minden valami semmi után előtt között alatt neked "
          "nekem engem téged ma igen jó lett ki be fel le más ne ben",
    "tr": "ve bir bu da de için ile çok ne o ben sen biz siz ama gibi "
          "daha var yok mi mı mu mü ki en kadar sonra önce olarak olan "
          "oldu değil her şey şu ya bana sana beni seni bunu onu nasıl "
          "neden çünkü şimdi bugün burada veya eğer hiç bile olduğu "
          "tarafından senin benim",
    "sv": "och i att det som en på är av för med den till inte om ett "
          "har de du jag vi så var men sig kan ska när hur vad från "
          "eller mer mycket man min din sin mig dig honom henne oss er "
          "där här nu bara också efter innan något någon inget alla blir "
          "blev varför eftersom idag ditt mitt vill några utan själv "
          "skulle kunde alltid kanske göra gör använda få får ut upp "
          "tillbaka genom denna detta dessa vår våra deras vilka än dem "
          "in ta just se klar ha e del tom hem ser dag all per par bil "
          "ja igen fel",
    "da": "og i at det som en på er af for med den til ikke om et har de "
          "du jeg vi så var men sig kan skal når hvordan hvad fra eller "
          "mere meget man min din sin mig dig ham hende os der her nu "
          "kun også efter før noget nogen intet alle bliver blev hvorfor "
          "fordi dag dit mit vil være blive nogle uden selv hvis kunne "
          "skulle altid måske gøre gør bruge bruger få får sådan ud op "
          "tilbage gennem denne dette disse vores jeres deres hvilke end "
          "igen se vis over dem nyt del tom klar have nå al lang bare "
          "par ser bil da morgen to",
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
          "jotka näiden näitä niitä niiden tätä ennen jälkeen ehkä "
          "oikein todella olemme olisi pitää täytyy sinulle minulle ne "
          "et saat alla tuo oma alle",
    "hr": "i je u se na da za od s su ne to što kao ali bi iz o po sam "
          "si smo ste ili nije biti bio bila bilo koji koja koje kako "
          "kada gdje zašto jer samo još više vrlo sve nešto ništa ovdje "
          "danas svoj svoje moj tvoj mi ti ga ju mu ako nakon prije "
          "između te će ću ćeš može možete vaš vaše vam vas ovaj ova ovo "
          "ove tih toga taj ima bez nisam nisi zato možda li do a kad "
          "treba sa svoju dan jeste pri uz ta vi ja dom ko ni pod nad tu "
          "par tim",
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
    "id": "yang dan di itu dengan untuk tidak ini dari dalam akan "
          "pada juga saya ke karena tersebut bisa ada mereka lebih "
          "kata tahun sudah atau saat oleh menjadi orang ia telah "
          "adalah seperti kami kamu anda kita aku dia apa bagaimana "
          "mengapa kapan mana hanya masih sangat semua sesuatu sini "
          "hari jika agar bahwa kepada saja ketika setelah ingin mau "
          "sekali dapat tetap selama kalau harus sebuah memiliki "
          "merasa besok kemarin coba nggak gak banget boleh sebelum "
          "perlu lagi rasa tak",
    "vi": "và của là không có được cho một trong đã với này người những "
          "các để khi đến tôi bạn anh em chúng ta mình nó cũng như nhưng "
          "vì nếu thì rằng ở từ về ra vào lại sẽ đang rất nhiều gì sao "
          "đâu nào chỉ còn hơn tất cả hôm nay đây đó việc",
    "ru": "и в не на я что он с как это а то все она так его но да ты к "
          "у же вы за бы по только ее мне было вот от меня еще ещё нет о "
          "из ему теперь когда даже ну вдруг ли если уже или ни быть был "
          "него до вас опять уж вам ведь там потом себя ничего ей может "
          "они тут где есть надо для мы тебя их чем была сам чтоб без "
          "будто чего раз тоже себе под будет тогда кто этот который "
          "очень твой мой сегодня чтобы также при этого этой эти эта "
          "которые которая вами ваш ваша ваше ваших могут почему поэтому "
          "потому просто хочу хочешь думаю сейчас завтра вчера после во "
          "со тебе много ко",
    "uk": "і в не на я що він з як це а то все вона так його але та ти "
          "до у ж ви за б по тільки її мені було від мене ще ні про із "
          "йому тепер коли навіть якщо вже або бути був там потім себе "
          "нічого їй може вони тут де є треба для ми тебе їх ніж була "
          "без також буде тоді хто цей який дуже твій мій сьогодні щоб й "
          "чи ваш раз вас вам ваше ваших ваша вами хочу просто те той "
          "при завтра би о е уже",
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
          "болды болып болады керек ғана тағы менің сенің оның бірақ "
          "туралы кейін дейін арқылы немесе егер екен сіздің біздің "
          "барлық басқа тек қажет мүмкін маған саған оған сізге келеді",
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
    # Close to one above, and here so that they are not taken for it. A word
    # that both have must stand in both lists, or the smaller language wins.
    "gl": "o a os as de do da dos das e que un unha en no na nos nas "
          "non é por para con co coa se máis como mais ao á polo pola "
          "ou moi xa tamén el ela eles eu ti nós vós me che lle meu "
          "miña teu túa seu súa dun dunha nun nunha isto iso esta "
          "este hoxe agora aquí alí cando onde porque só todo nada "
          "algo hai sen sobre ata despois antes mellor ben facer vou "
          "teño son estou está ten foi podo pode quero aínda outro "
          "moito onte mañá ser cada",
    "ms": "yang dan di itu dengan untuk tidak ini dari dalam akan "
          "pada juga saya ke kerana boleh ada mereka lebih sudah atau "
          "oleh orang ia telah adalah ialah seperti kami awak anda "
          "kita dia apa bagaimana mengapa kenapa bila mana hanya "
          "masih sangat semua sesuatu sini hari jika bahawa kepada "
          "daripada sahaja selepas sebelum perlu mahu hendak apabila "
          "supaya semasa tiada lagi macam tak nak rasa cuba esok "
          "semalam mempunyai gembira",
    "af": "die en is nie het ek jy hy sy ons julle hulle dit wat van "
          "vir met op aan te om as maar ook by uit na oor sal kan "
          "moet was word my jou hom haar hierdie daardie baie nog net "
          "nou vandag hoe waar wanneer hoekom omdat want dan toe geen "
          "al meer so deur tot of gaan wees iets niks goed n se in",
    "ga": "an na agus is ar i le go do a ag sa ní tá bhí níl mé tú sé "
          "sí muid sibh siad seo sin ach nó mar faoi de den don ó as "
          "gach aon atá nach má cad conas cén anois inniu leis féin "
          "mo bheith nuair raibh bhfuil agam agat liom leat dom duit "
          "orm ort chun gan roimh tar éis maith",
    "fil": "ang ng sa na ay mga at ko mo ka ako ikaw siya kami tayo "
          "kayo sila ni si kay hindi may mayroon wala ito iyon iyan "
          "para kung dahil pero kaya lang din rin pa nang naman po ba "
          "ano sino saan kailan bakit paano niya nila namin natin "
          "ninyo akin iyong kanya gusto ngayon bukas kahapon mas "
          "isang upang mula o ngunit",
    "cy": "yn y yr i a ac o ar at am mae oedd wedi bod gan gyda dim "
          "nid ond neu fel sut beth pam pryd ble fi ti ef hi ni chi "
          "nhw fy dy ei ein eich eu hyn hwn hon hynny rwy'n mae'n dw "
          "i'r a'r o'r wnes roeddwn heddiw nawr iawn dda eto hefyd "
          "pan os cael gwneud mynd gallwch wrth hyd",
    "mn": "би бид чи та тэр энэ нь ба болон эсвэл юм байна байсан "
          "байгаа биш үгүй бол гэж гэсэн ямар яагаад хаана хэзээ яаж "
          "одоо өнөөдөр маргааш өчигдөр маш их бас л ч минь миний "
          "чиний түүний надад намайг танд таны энд тэнд бүх зөвхөн "
          "хүн юу хэн мөн болно байх хийх дээр дараа өмнө учир гэхдээ",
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
    "mk": "ѓѕјљњќџ", "kk": "ёщъыэәғқңөұүһі", "mn": "ёщъыэөү",
    "gl": "áéíñóúü", "ms": "é", "af": "êëéèôöïûü", "ga": "áéíóú",
    "fil": "ñ", "cy": "âêîôûŵŷ",
    "ar": "أإآةىكيؤئء", "fa": "آپچژکگیئؤء", "ur": "آٹپچڈڑژکگںہھیےئؤء",
    "ps": "آټپچځڅډړږښکګڼیېۍئ",
}
_GROUPS = {
    "latin": tuple("en cs sk pl de nl fr es pt it ro ca hu tr sv da nb fi hr "
                   "sl et lv lt id vi gl ms af ga fil cy".split()),
    "cyrillic": tuple("ru uk bg sr mk kk mn".split()),
    "arabic": tuple("ar fa ur ps".split()),
}
_COMMON = {
    "latin": frozenset("abcdefghijklmnopqrstuvwxyz'"),
    "cyrillic": frozenset("абвгдежзийклмнопрстуфхцчшьюя'"),
    "arabic": frozenset("ابتثجحخدذرزسشصضطظعغفقلمنهو"),
}
_WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")

# INTRODUCED HEURISTICS. A frequent word gives its language one point, or
# POINT_NAME where it may be part of a name; a word with marked letters gives
# POINT_LETTERS to a language that writes with all of them and takes one from
# each that doesn't. A word with a capital letter can be a name from
# anywhere: half of that. The best language is the answer with a point and a
# half, a point more than the next one and, in a longer text, one more for
# every 50 words.
POINT_LETTERS = 0.5
POINT_NAME = 0.5
LEAST_POINTS = 1.5
LEAST_AHEAD = 1.0
AHEAD_PER_WORD = 0.02
# Written Danish and Norwegian share most words: either is a better answer
# than none, so only the language behind both has to be far off.
_ALIKE = {"da", "nb"}
_WITHOUT_MARKS = str.maketrans("áäčďéěíľňóôřšťúůýž", "aacdeeilnoorstuuyz")
# Every longer Kazakh text has one of these letters; Mongolian, Tatar and
# Belarusian, which share its others, have none of them.
_KAZAKH = re.compile("[қғұ]", re.IGNORECASE)
# Azerbaijani looks like Turkish but for this letter.
_AZERBAIJANI = re.compile("ə", re.IGNORECASE)
# How much of a text the best language's frequent words must be, in hundredths.
# Without it a longer text in a language not listed here collected enough
# points by accident (Albanian as French, Welsh as Spanish). Set below what
# 95 of 100 texts in the language itself have, for most of them half of it
# (docs/SPEECH-AZURE.md). A language that isn't here has letters of its own
# (ř, ł, ő, ğ) or is far from all others: a share cost it right answers and
# kept nothing out.
LEAST_SHARE = {
    "en": 15, "fr": 15, "es": 15, "pt": 15, "ca": 15, "gl": 15,
    "it": 12, "nl": 12, "af": 12, "ga": 12, "fil": 12, "cy": 12,
    "ro": 10, "sv": 10, "da": 10, "bg": 10, "mk": 10,
    "de": 8, "nb": 8, "id": 8, "ms": 8, "mn": 4,
}
# A text of one language may hold words in another script (names, terms).
LEAST_SHARE_OF_SCRIPT = 0.5


@lru_cache(maxsize=None)
def _index(script):
    """{word: the languages of *script* it is frequent in}. Czech and
    Slovak also as many people type them, without the marks."""
    index = {}
    for language in _GROUPS[script]:
        words = _WORDS[language]
        if language in ("cs", "sk"):
            words += " " + words.translate(_WITHOUT_MARKS)
        for word in set(words.split()):
            index[word] = index.get(word, ()) + (language,)
    return index


# Between two words of one sentence.
_ON_ITS_WAY = re.compile(r"[\s,'’/&+-]*")


def _words_in(text):
    """(the word, the word as it is in the lists, whether it is a name as
    often as not) of each word of *text*: one with a capital letter inside
    a sentence ("Vision Pro"), unless everything is in capitals, or one
    letter with a full stop ("U.S.")."""
    capitals = text.isupper()
    until = 0
    for match in _WORD.finditer(text):
        written = match.group(0)
        name = bool(until and written[:1].isupper() and not capitals
                    and _ON_ITS_WAY.fullmatch(text, until, match.start()))
        until = match.end()
        if len(written) == 1 and text[until:until + 1] == ".":
            name = True
        yield written, written.lower().replace("’", "'"), name


def _points(text, script):
    """({language: points}, {language: its frequent words}, words)."""
    index, common = _index(script), _COMMON[script]
    languages = _GROUPS[script]
    points = dict.fromkeys(languages, 0.0)
    frequent = dict.fromkeys(languages, 0)
    words = 0
    for written, word, name in _words_in(text):
        words += 1
        for language in index.get(word, ()):
            frequent[language] += 1
            points[language] += POINT_NAME if name else 1
        marked = set(word) - common
        if marked:
            weight = 1.0 if written[:1] == word[:1] else 0.5
            for language in languages:
                fits = marked <= _LETTER_SETS[language]
                points[language] += weight * (POINT_LETTERS if fits else -1)
    if "kk" in points and not _KAZAKH.search(text):
        points["kk"] = 0.0
    if "tr" in points and _AZERBAIJANI.search(text):
        points["tr"] = 0.0
    return points, frequent, words


def _by_words(text, script, or_a_relative=False):
    points, frequent, words = _points(text, script)
    best, second, third, *others = sorted(
        points, key=points.get, reverse=True)
    if {best, second} == _ALIKE and points[best] > points[second]:
        second = third
    if or_a_relative:
        second = next(one for one in (second, third, *others)
                      if one != best and not _related(one, best))
    ahead = points[best] - points[second]
    if (points[best] >= LEAST_POINTS
            and ahead >= max(LEAST_AHEAD, words * AHEAD_PER_WORD)
            and frequent[best] * 100 >= words * LEAST_SHARE.get(best, 0)):
        return best
    return None


_LETTER_SETS = {language: frozenset(letters)
                for language, letters in _LETTERS.items()}

# Words that tell Hindi, Nepali and Marathi apart, in the same script.
_DEVANAGARI = {
    "hi": frozenset(("है हैं और में के की का को से यह नहीं आप भी पर जो या "
                     "मैं हो था थी करें करने लिए अपने ने एक वह इस तो ही कि "
                     "कर हम तुम मुझे क्या अब कुछ बहुत थे गया रहा रही सकते "
                     "करना हूँ हूं साथ उस उन लेकिन").split()),
    "ne": frozenset(("छ छन् हुन्छ र मा पनि गर्न यो तपाईं हो को ले लाई छैन "
                     "गर्नुहोस् भने भन्ने गरेको गर्ने अनि तर म मलाई तिमी "
                     "यस त्यो धेरै थियो भयो गर्छ सक्नुहुन्छ प्रयोग लागि "
                     "हरू बाट सँग रहेको").split()),
    "mr": frozenset(("आहे आहेत आणि मी तू नाही हे मला च्या करा तुमच्या साठी "
                     "आता ते ती हा असे होते होता होती केला केली आपण आपल्या "
                     "करू पण काय खूप किंवा मध्ये वर तुम्ही माझ्या").split()),
}


def _devanagari(text):
    # Its vowel signs are no word characters for "re": cut at spaces.
    words = re.split(r"[\s।,.!?:;\"'()–—-]+", text)
    found = {name: sum(word in frequent for word in words)
             for name, frequent in _DEVANAGARI.items()}
    best, second = sorted(found, key=found.get, reverse=True)[:2]
    # Marathi is only told apart: the voice doesn't have it.
    return best if best != "mr" and found[best] > found[second] else None


def _chinese(text):
    if len(_CANTONESE.findall(text)) >= 2:
        return "zh-hk"
    traditional = len(_TRADITIONAL.findall(text))
    return "zh-tw" if traditional > len(_SIMPLIFIED.findall(text)) else "zh"


def language_of(text, or_a_relative=False):
    """The locale *text* is written in, or None when it does not say it
    clearly. *or_a_relative*: also when it can be a close relative's as
    well; then the one that stands first in _GROUPS."""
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
        language = _by_words(text, script, or_a_relative)
    elif script == "han":
        language = _chinese(text)
    elif script == "devanagari":
        language = _devanagari(text)
    else:
        language = {"hangul": "ko", "other": None}.get(script, script)
    return _NAMES[language] if language else None


# ── Passages in another language ────────────────────────────────────────
# A sentence read in another language's sounds can't be understood, so each
# sentence and each quotation is looked at by itself. INTRODUCED HEURISTICS:
# the rules of _from_around, for a sentence that doesn't show its language;
# and how far ahead a language must be of a relative the text is in. A
# sentence taken for the relative's is the most frequent error, and one read
# as the relative's is still understood.
#
# The voice reads one sentence in one language (azure_speech.ssml), so a
# passage is one or more whole sentences, or a quotation, which is then read
# as a sentence. A foreign word in a sentence stays in the sentence's: people
# say "fresh start" in Czech, and not as in English (Peter, 2026-12-29).
AHEAD_OF_RELATIVE = 2.0
_RELATIVES = tuple(map(frozenset, (
    ("cs", "sk"), ("da", "nb", "sv"), ("id", "ms"), ("nl", "af"),
    ("es", "pt", "gl", "ca", "it"), ("hr", "sl"),
    ("ru", "uk", "bg", "mk", "sr"))))

# What stands between two quotation marks, in one line. A mark that is none
# (an apostrophe) only cuts a sentence: nothing wrong comes of it.
_QUOTATION = re.compile(
    "„([^„“”\"\n]+)[“”\"]|“([^“”\n]+)[”“]|«([^«»\n]+)»|»([^«»\n]+)«"
    "|‹([^‹›\n]+)›|›([^‹›\n]+)‹|「([^「」\n]+)」|『([^『』\n]+)』"
    "|\"([^\"\n]+)\"|[‚‘]((?:[^‚‘’\n]|(?<=\\w)’(?=\\w))+)[’‘]"
    "|(?<!\\w)'(?=\\S)((?:[^'\n]|(?<=\\w)'(?=\\w))+)'(?!\\w)")
# Stands for a quotation's words while the sentence around it is looked at.
_QUOTED = "\ufffc"
# Signs that stand together, with the space behind them, or a line's end.
# Each run is matched whole and once, so a long one takes no time.
_SIGNS = re.compile(r"([^\w\s]+)(?=(\s*))|\n")
_ENDS_BEFORE_A_SPACE = re.compile("[.!?…։۔।]")
_ENDS_ANYWHERE = re.compile("[。！？｡]+[」』”’]*")
_LETTER_OR_DIGIT = re.compile(r"[^\W_]")
_SIGNS_AFTER = re.compile(r".[,;:.!?…)\]]*")


def _related(one, other):
    return any({one, other} <= some for some in _RELATIVES)


def _language(locale):
    return (locale or "").split("-")[0]


def _points_ahead(text, of, before):
    """How many points *text* has more for the one language than for the
    other; None when they share no word list."""
    of, before = _language(of), _language(before)
    for script, languages in _GROUPS.items():
        if of in languages and before in languages:
            points = _points(text, script)[0]
            return points[of] - points[before]
    return None


# A sentence stands out of the text around it only when at least this many
# of its words can't be the text's, and the evidence for the sentence's own
# language is this many times that for the text's.
LEAST_EVIDENCE = 2
EVIDENCE_AGAINST = 4


def _stands_out(text, its, around):
    """Whether *text*, found to be in the language *its*, can't just as well
    be in *around*. For it speak words that are frequent in *its* and not in
    *around*, and words with letters only *its* writes with; against it words
    that are frequent in *around* only. What may be a name says nothing."""
    group = next((script for script, languages in _GROUPS.items()
                  if its in languages and around in languages), None)
    if group is None:
        # Another script, or one that is told by its signs.
        return True
    index, common = _index(group), _COMMON[group]
    own = against = 0
    for _written, word, name in _words_in(text):
        if name:
            continue
        languages = index.get(word, ())
        marked = set(word) - common
        if its in languages and around not in languages:
            own += 1
        elif around in languages and its not in languages:
            against += 1
        if marked and marked <= _LETTER_SETS[its] and (
                not marked <= _LETTER_SETS[around]):
            own += 1
    return own >= max(LEAST_EVIDENCE, against * EVIDENCE_AGAINST)


def _clearly(text, around):
    """The locale *text*, a passage of a text in *around*, clearly shows, or
    None. One language is one locale: in a text in en-GB that one."""
    found = language_of(text, or_a_relative=bool(around))
    if found is None or around is None:
        return found
    if _language(found) == _language(around):
        return around
    if _language(around) == "ja" and _language(found) == "zh":
        # A Japanese word can be written without kana.
        return None
    if not _stands_out(text, _language(found), _language(around)):
        return None
    ahead = _points_ahead(text, found, around)
    if ahead is not None and ahead < AHEAD_OF_RELATIVE and _related(
            _language(found), _language(around)):
        return None
    return found


def _from_around(text, before, after, line, around):
    """The locale of a sentence that shows none, in a text in *around*.
    *before*, *after*: the nearest ones shown around it; *line*: the one its
    line is all in, shown twice or more. None: there is none. Another one
    than *around* only between two sentences in it or in a line that is all
    in it, and only when nothing speaks for *around*."""
    other = before if before and before == after else line
    if not other:
        return around
    leans = around and (_points_ahead(text, around, other) or 0) > 0
    return around if leans else other


def _ends(line):
    """Where each sentence of a line ends, its last signs and the space
    after them included; and what introduces a quotation ("You wrote: ")."""
    until = 0
    for match in _SIGNS.finditer(line):
        if match.end() <= until:
            # A line's end that belongs to the sentence before it.
            continue
        signs, space = match.groups()
        if signs is None:
            until = match.end()
            yield until
            continue
        last = _ENDS_BEFORE_A_SPACE.search(signs) if space else None
        for mark in _ENDS_ANYWHERE.finditer(
                signs, 0, last.start() if last else len(signs)):
            until = match.start() + mark.end()
            if until == match.end():
                until += len(space)
            yield until
        if last or space and signs.endswith(":"):
            until = match.end() + len(space)
            yield until


# "5. Mai", "J. Novák", "Dr. Smith".
_NO_END = re.compile(
    r"(?<!\w)(?:\d+|[^\W\d_]|Dr|Mr|Mrs|Ms|St|Prof|Ing|Mgr|Nr|vs|sv|bzw)\.$")
_YEAR = re.compile(r"(?<!\d)\d{4}\.$")
_NEXT = re.compile(f"[^\\W_]|{_QUOTED}")


def _goes_on(line, end, small_letters):
    """Whether the full stop before *end* belongs to a number, an initial or
    a title, or stands before a small letter: "3. ledna", "am 3. Mai",
    "12. 5. 2026", "the U.S. is", "např. když". *small_letters*: the line
    has no other, so they say nothing."""
    said = line[max(0, end - 12):end].rstrip()
    following = _NEXT.search(line, end, end + 40)
    if not said.endswith(".") or not following:
        return False
    following = following.group()
    if following.islower() and not small_letters or following.isdigit():
        return True
    return bool(_NO_END.search(said)) and not (
        following.isupper() and _YEAR.search(said))


def _sentences(line):
    """(start, end) of each sentence of a line."""
    start, small_letters = 0, line.islower()
    for end in _ends(line):
        if _goes_on(line, end, small_letters):
            continue
        yield start, end
        start = end
    if start < len(line):
        yield start, len(line)


def _quotations(line):
    """([(start, end) of the words of each quotation], *line* with a sign in
    the place of every one of them)."""
    found = [match.span(match.lastindex)
             for match in _QUOTATION.finditer(line)]
    without = list(line)
    for start, end in found:
        without[start:end] = _QUOTED * (end - start)
    return found, "".join(without)


def _unquoted(text):
    return "\n".join(
        _quotations(line)[1] for line in (text or "").split("\n"))


# INTRODUCED HEURISTIC: of two languages in a text the one whose sentences
# are this many times as long together is the text's; nearer than that it is
# close.
CLEARLY_MORE = 1.5


def _lengths(text, locales):
    """{one of *locales*: the length, in Latin letters, of the sentences
    that are more in it than in the others}, and the locale of the first
    such sentence."""
    lengths, first = dict.fromkeys(locales, 0), None
    for line in text.splitlines(keepends=True):
        for start, end in _sentences(line):
            sentence = line[start:end]
            its = language_of(sentence)
            if its not in lengths:
                points = {}
                for script, languages in _GROUPS.items():
                    mine = [one for one in locales
                            if _language(one) in languages]
                    if mine:
                        of_all = _points(sentence, script)[0]
                        points.update((one, of_all[_language(one)])
                                      for one in mine)
                best = max(points.values(), default=0)
                its = [one for one in points if points[one] == best > 0]
                if len(its) != 1:
                    continue
                (its,) = its
            lengths[its] += sum(worth * len(pattern.findall(sentence))
                                for _name, pattern, worth in _SCRIPTS)
            first = first or its
    return lengths, first


def language_around_quotations(text, conversations=lambda: None):
    """The locale most of *text* is in, apart from what it quotes; that of
    all of it comes from ``language_of``. Where sentences are in different
    languages the longer part counts, whatever the marks on the letters of
    the other. Where that is close it is the answer of *conversations*(), if
    that is one of the two, or the first sentence's."""
    text = _unquoted(text)[:SAMPLE_CHARS]
    whole = language_of(text)
    shown = {whole} | {language_of(line[start:end])
                       for line in text.splitlines(keepends=True)
                       for start, end in _sentences(line)}
    shown.discard(None)
    if len(shown) < 2:
        return whole
    lengths, first = _lengths(text, sorted(shown))
    best, second = sorted(lengths, key=lengths.get, reverse=True)[:2]
    if lengths[best] >= lengths[second] * CLEARLY_MORE:
        return best
    around = conversations()
    return around if around in (best, second) else first


# INTRODUCED HEURISTIC: so few sentences show their language no better than
# a sentence inside a text does ("Ten sen se vrací." is all Galician words).
SHORT_SENTENCES = 2


def is_short(text):
    """Whether *text* has at most SHORT_SENTENCES sentences."""
    return len(text) < SAMPLE_CHARS and len(sentences(text)) <= (
        SHORT_SENTENCES)


def language_in(text, around):
    """The locale of a reply in a conversation in *around*, or of a part of
    a reply in *around*, apart from what it quotes. A short one leaves
    *around* only on the evidence that a sentence inside a text needs."""
    if around and is_short(text):
        return _clearly(_unquoted(text), around) or around
    return language_around_quotations(text, lambda: around) or around


def _before_each(shown):
    """For each place in *shown* (locales, None where none is shown):
    (the nearest one before it, the one all before it are in when that is
    shown twice or more)."""
    out, nearest, one, times = [], None, None, 0
    for its in shown:
        out.append((nearest, one if times > 1 else None))
        if its:
            times += 1
            one = its if times == 1 or its == one else None
            nearest = its
    return out


def _of_line(line, around):
    """([the locale of each sign of *line*], [the locale each of its
    sentences shows clearly, or None]). A quotation is looked at apart from
    its sentence, first as a whole, then as a line of its own; its marks
    belong to it."""
    quotations, without = _quotations(line)
    sentences = list(_sentences(without))
    shown = [_clearly(without[start:end], around) for start, end in sentences]
    before = _before_each(shown + [None])
    after = _before_each(shown[::-1])[::-1]
    out = []
    for n, (start, end) in enumerate(sentences):
        said, its = without[start:end], shown[n]
        if its is None and said.rstrip().endswith(":"):
            # "You wrote:" is not in the language of what it introduces.
            its = _from_around(said, None, None, before[n][1], around)
        elif its is None:
            its = _from_around(said, before[n][0], after[n][0],
                               before[-1][1], around)
        out += [its] * (end - start)
    for start, end in quotations:
        inside = line[start:end]
        whole = _clearly(_quotations(inside)[1], out[start])
        its = _of_line(inside, whole or out[start])[0]
        # What follows it without a space (”, or ”.) belongs to it too.
        until = _SIGNS_AFTER.match(line, end).end()
        out[start - 1:until] = its[:1] + its + its[-1:] * (until - end)
    return out, shown


def passages(text, locale, marked=()):
    """[(piece, its locale)] of a text in *locale*; the pieces together are
    the text. Another locale only where a sentence or a quotation clearly
    shows it; one that doesn't has the language around it.

    *marked*: [(start, end, its locale)] where the text's writer says it.
    That counts as it stands, also inside a sentence, and says nothing
    about the words around it."""
    looked_at, at = [], 0
    for start, end, _its in marked:
        looked_at += [text[at:start],
                      re.sub(r"\S", _QUOTED, text[start:end])]
        at = end
    lines = "".join(looked_at + [text[at:]]).splitlines(keepends=True)
    read = [_of_line(line, locale) for line in lines]
    # Of each line the first locale shown in it and the last.
    ends = [[its for its in shown if its] or [None] for _out, shown in read]
    before = _before_each([its[-1] for its in ends])
    after = _before_each([its[0] for its in reversed(ends)])[::-1]
    out = []
    for n, line in enumerate(lines):
        of_signs = read[n][0]
        if ends[n] == [None]:
            # A line that shows none, between two that show the same.
            around = _from_around(line, before[n][0], after[n][0], None,
                                  locale)
            if around != locale:
                of_signs = _of_line(line, around)[0]
        out += of_signs
    for start, end, its in marked:
        # An opening mark before it belongs to it.
        while start and not (text[start - 1].isalnum()
                             or text[start - 1].isspace()):
            start -= 1
        out[start:end] = [its] * (end - start)
    pieces, start = [], 0
    for line in lines:
        until = start + len(line)
        for end in range(start + 1, until + 1):
            if end == until or out[end] != out[start]:
                pieces.append((text[start:end], out[start]))
                start = end
    return joined(pieces)


def _surely_ends(line, end):
    """Whether a sentence ends at *end*, one of _ends, also for the voice:
    not at a colon, before a small letter, after a number, an initial or a
    title, or where a quotation goes on without a space (「…。」と)."""
    before = line[:end]
    said = before.rstrip()
    following = _LETTER_OR_DIGIT.search(line, end, end + 40)
    return bool(
        following and not following.group().islower()
        and not said.endswith(":") and not _NO_END.search(said[-8:])
        and not (said == before and said.endswith(tuple("」』”’"))))


def sentences(text):
    """The sentences of *text*, for a request that has to name each. In
    doubt two stay one: a sentence that is torn is heard."""
    out = []
    for line in text.splitlines(keepends=True):
        start = 0
        ends = [end for end in _ends(line) if _surely_ends(line, end)]
        for end in ends + [len(line)]:
            one, start = line[start:end], end
            if out and not _LETTER_OR_DIGIT.search(one):
                out[-1] += one
            elif out and not _LETTER_OR_DIGIT.search(out[-1]):
                out[-1] += one
            elif one:
                out.append(one)
    return out


def joined(pieces):
    """Neighbours in one language as one piece; signs without a word (a
    closing quotation mark) belong to what stands before them."""
    out = []
    for piece, locale in pieces:
        if out and (out[-1][1] == locale
                    or not _LETTER_OR_DIGIT.search(piece)):
            out[-1] = (out[-1][0] + piece, out[-1][1])
        elif out and not _LETTER_OR_DIGIT.search(out[-1][0]):
            out[-1] = (out[-1][0] + piece, locale)
        else:
            out.append((piece, locale))
    return out
