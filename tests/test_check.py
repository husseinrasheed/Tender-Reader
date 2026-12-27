from tender_reader import check


def test_the_search_check_works_with_the_real_models():
    assert "question answered" in check._search()
