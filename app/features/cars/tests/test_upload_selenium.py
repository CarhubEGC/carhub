"""Write-path Selenium test, run on the isolated app backed by FakeNodo."""

import os
from uuid import uuid4

import pytest
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

from app.features.cars.seeders import SAMPLE_CAR_CSV
from tests.selenium_support import close_driver, initialize_driver

pytestmark = pytest.mark.e2e


def test_car_csv_form_publishes_to_fakenodo():
    host = os.getenv("SELENIUM_UPLOAD_TARGET_URL")
    if not host and not os.getenv("CI"):
        pytest.skip("The write test needs an isolated app backed by FakeNodo (SELENIUM_UPLOAD_TARGET_URL).")
    assert host, "Set SELENIUM_UPLOAD_TARGET_URL to the isolated app backed by FakeNodo."
    driver = initialize_driver()
    try:
        wait = WebDriverWait(driver, 25)
        driver.get(f"{host}/login")
        driver.find_element(By.NAME, "email").send_keys("user1@example.com")
        driver.find_element(By.NAME, "password").send_keys("1234")
        driver.find_element(By.ID, "submit").click()
        wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, 'a[href="/logout"]')))
        driver.get(f"{host}/dataset/upload")
        driver.find_element(By.LINK_TEXT, "Upload a car CSV dataset").click()

        title = f"Selenium car upload {uuid4().hex[:8]}"
        driver.find_element(By.ID, "title").send_keys(title)
        driver.find_element(By.ID, "desc").send_keys("Synthetic car dataset uploaded by Selenium")
        Select(driver.find_element(By.ID, "publication_type")).select_by_value("none")
        driver.execute_script(
            """
            const [input, name, bytes] = arguments;
            const selection = new DataTransfer();
            selection.items.add(new File([new Uint8Array(bytes)], name, {type: 'text/csv'}));
            input.files = selection.files;
            input.dispatchEvent(new Event('change', {bubbles: true}));
            """,
            driver.find_element(By.ID, "csv_file"),
            SAMPLE_CAR_CSV.name,
            list(SAMPLE_CAR_CSV.read_bytes()),
        )
        driver.find_element(By.ID, "submit").click()

        wait.until(EC.url_contains("/doi/10.5072/"))
        assert wait.until(EC.visibility_of_element_located((By.CSS_SELECTOR, "h1"))).text == title
        preview = wait.until(EC.visibility_of_element_located((By.ID, "csv-preview")))
        assert "Demo Motors" in preview.text
        assert driver.find_element(By.LINK_TEXT, "Download CSV").is_displayed()
    finally:
        close_driver(driver)
