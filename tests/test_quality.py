from tender_reader.quality import arabic_problem, clean_text, text_layer_problem

ARABIC = "يقدم المتنافس ضماناً ابتدائياً من قيمة العرض ساري المفعول لمدة تسعين يوماً وصورة السجل التجاري وشهادة الزكاة"
ENGLISH = "The deadline for submission of bids is 15 March 2027 at 10:00 local time."


def test_good_text_is_kept():
    assert text_layer_problem(ARABIC) == ""
    assert text_layer_problem(ENGLISH) == ""
    assert text_layer_problem(ENGLISH + "\n" + ARABIC) == ""


def test_back_to_front_arabic_is_bad():
    assert "back to front" in arabic_problem(ARABIC[::-1])
    words_kept_in_place = " ".join(word[::-1] for word in ARABIC.split())
    assert "back to front" in arabic_problem(words_kept_in_place)


def test_broken_and_garbled_text_is_bad():
    assert "single letters" in arabic_problem(" ".join(ARABIC.replace(" ", "")))
    assert "garbled" in text_layer_problem(ENGLISH.replace("e", "\ue001"))
    assert text_layer_problem("Page 3") == "no text layer"


def test_clean_text_repairs_without_changing_numbers():
    assert clean_text("\ufe8d\ufedf\ufea4\ufee4\ufeea") == "الحمه"
    assert clean_text("ضمان بنسبة %2.5 من القيمة") == "ضمان بنسبة 2.5% من القيمة"
    assert clean_text("bond of 5% and 10") == "bond of 5% and 10"
    assert clean_text("نسبة 5% و 10") == "نسبة 5% و 10"
