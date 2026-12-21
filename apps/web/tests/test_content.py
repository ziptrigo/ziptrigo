"""The website's content against the products and the files on disk."""

from pathlib import Path

import pytest
from django.contrib.staticfiles import finders
from PIL import Image

from apps.core.products import get_products
from apps.web.content.apps import APPS
from apps.web.content.faq import FAQS, RESERVED_IDS

pytestmark = pytest.mark.unit


def test_every_registered_product_has_one_website_entry():
    labels = [product.label for product in get_products()]
    assert sorted(app.label for app in APPS) == sorted(labels)


def test_slugs_and_labels_are_unique():
    assert len({app.slug for app in APPS}) == len(APPS)
    assert len({app.label for app in APPS}) == len(APPS)


def test_every_app_has_the_pieces_a_page_needs():
    for app in APPS:
        assert app.tagline and app.intro and app.features and app.use_cases and app.free
        assert all(feature.title and feature.text for feature in app.features)


def test_every_screenshot_exists_with_its_declared_size():
    for app in APPS:
        for shot in app.screenshots:
            for name in (shot.src, shot.still_src):
                if not name:
                    continue
                assert name.startswith(f'web/screenshots/{app.slug}/')
                path = finders.find(name)
                assert path, f'{name} is missing'
                with Image.open(Path(path)) as image:
                    assert image.size == (shot.width, shot.height), name


def test_screenshots_are_light_enough_to_load_fast():
    for app in APPS:
        for shot in app.screenshots:
            assert Path(finders.find(shot.src)).stat().st_size < 150_000, shot.src


def test_faq_ids_are_unique_and_do_not_clash_with_the_layout():
    ids = [item.id for item in FAQS]
    assert len(set(ids)) == len(ids)
    for item in FAQS:
        assert item.id not in RESERVED_IDS and not item.id.endswith('-title')


def test_no_credit_amount_is_written_in_the_content():
    import re

    text = ' '.join(
        [item.answer for item in FAQS]
        + [part for app in APPS for part in (app.intro, *app.free, *app.paid)]
    )
    assert not re.search(r'\b\d+\s+credits?\b', text)
