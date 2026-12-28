import pytest

from tender_reader import check


def test_the_search_check_works_with_the_real_models():
    assert "question answered" in check._search()


def test_the_reading_check_works_with_the_real_reader():
    assert "of an Arabic scan were read" in check._reading()


def test_one_misread_word_is_no_failure_but_unread_arabic_is():
    page = " ".join(check.WORDS)
    assert check._enough(page.replace("الضمانات", "الضمائات"))
    with pytest.raises(RuntimeError, match="only 3 of"):
        check._enough("15/03/2027 45,500 18,250 only the numbers")


def test_lost_lines_are_noticed():
    # What Tesseract 5.5 dropped before its line filter was switched off.
    lost = {"الضمانات", "المطلوبة", "الكمية", "لوحة", "تحكم", "المستندات"}
    with pytest.raises(RuntimeError):
        check._enough(" ".join(w for w in check.WORDS if w not in lost))
