"""Local classification. Never transmit a statement or merchant list to a model."""

import re

# Match whole tokens so short names do not match inside unrelated businesses.
# The more specific phrases take precedence over broad merchant types.
PATTERNS = {
    "health": r"סופר פארם|סופרפארם|super pharm|בית מרקחת|בתי מרקחת|פארמה|מכבי פארם|כללית|קופת חולים|מכבי שירותי בריאות|רפוא[הת]|רופאים|מרפאת|רפואי|רפואה ובריאות|pharmacy|healthcare|אופטיקה|רופא שיניים",
    "insurance": r"ביטוח|ביטוחים|insurance|הראל חברה לביטוח|מגדל חברה לביטוח",
    "education": r"גן ילדים|גן הילד|גני ילדים|גן פרטי|מעון יום|מעונות יום|צהרון|צהרונים|חינוך|שכר לימוד|בית ספר|אוניברסיטת|מכללת|לימודים|kindergarten|daycare|tuition|education",
    "fuel": r"תחנת דלק|תחנות דלק|דלק|תדלוק|דלקים|סונול|דור אלון|פזומט|פז חברת נפט|פז תחנת|פז צהוב|דלקן|ten fuel|sonol|dor alon|fuel|gasoline",
    "transport": r"פנגו|סלופארק|פנגו מילגם|רב קו|רכבת ישראל|אגד|מוניות|חניה|חניון|חניוני|תחבורה|כביש 6|כביש שש|דרך ארץ הייווייז|מנהרות הכרמל|מוסך|רכב|pango|gett|gettaxi|moovit|uber|parking|transportation",
    "restaurants": r"מסעד[התו]+|בתי קפה|קפה|ארומה|גרג קפה|מקדונלדס|מקדונלד ס|פיצריה|פיצה|בורגר|סושי|שווארמה|פלאפל|גלידריה|תן ביס|סיבוס|פז ילו קפה|restaurant[s]?|cafe|mcdonald s|mcdonalds|pizza|10bis",
    "groceries": r"סופרמרקט|סופר מרקט|סופר|מרכולים|מרכול|רשתות מזון|מכולת|מזון|שופרסל|שופר סל|רמי לוי|ויקטורי|יוחננוף|פייסל|פיסל|חצי חינם|מחסני השוק|אושר עד|קרפור|טיב טעם|קשת טעמים|שוק מהדרין|פרשמרקט|פרש מרקט|יינות ביתן|סאלח דבאח|דבאח ובניו|אלונית|מגה בעיר|סופר יודה|AM PM|סופרמרקטים|מאפיית|קצביה|ירקות ופירות|shufersal|rami levy|carrefour|grocer(?:ies|y)|supermarket",
    "clothing": r"אופנה|ביגוד|הלבשה|הנעלה|נעליים|נעלי|זארה|קסטרו|רנואר|פוקס ויזל|עדיקה|טרמינל איקס|zara|h m|nike|adidas|terminal x|asos|shein|clothing|fashion",
    "housing": r"שכר דירה|שכירות|משכנתא|דיור|ועד בית|rent|mortgage",
    "electronics": r"מוצרי חשמל|מחשבים|אלקטרוניקה|מחסני חשמל|אייבורי|ksp|electronics",
    "utilities": r"חשמל|ארנונה|עיריית|עירית|מי כרמל|תאגיד מים|פזגז|אמישראגז|סופרגז|utilities|מים וגז",
    "telecom": r"תקשורת|טלפון|סלולר|בזק|סלקום|פרטנר|פלאפון|הוט מובייל|גולן טלקום|אינטרנט|cellcom|partner communications|telecom",
    "subscriptions": r"מנויים|נטפליקס|ספוטיפיי|נטפליקס ישראל|netflix|spotify|youtube premium|google one|disney plus|chatgpt|openai|subscriptions",
    "travel": r"מלון|מלונות|תעופה|טיסות|נסיעות לחו ל|תיירות|אל על|ישראייר|ארקיע|airbnb|booking com|hotel[s]?|travel|wizz air|ryanair",
    "leisure": r"בילוי|בילויים|פנאי|קולנוע|סינמה סיטי|יס פלאנט|תיאטרון|מוזיאון|חדר כושר|מועדון כושר|הולמס פלייס|ספורט|cinema|fitness",
    "home": r"ציוד לבית|לבית ולגן|ריהוט|רהיטים|כלי בית|איקאה|הום סנטר|ikea|home center",
    "cash": r"משיכת מזומן|משיכת מזומנים|כספומט|atm",
    "fees": r"עמלה|עמלות|דמי כרטיס|דמי ניהול|bank fees",
    "shopping": r"אמזון|אליאקספרס|עלי אקספרס|amazon|amzn mktp|aliexpress|temu|ebay|קניות באינטרנט",
}
RULES = [
    (c, re.compile(r"(?<!\w)(?:" + p + r")(?!\w)", re.I)) for c, p in PATTERNS.items()
]


def classify(name, sector=""):
    for value in (name, sector):
        for category, pattern in RULES:
            if pattern.search(value):
                return category
    return "unknown"
