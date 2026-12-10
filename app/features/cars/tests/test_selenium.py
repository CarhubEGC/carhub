import pytest
from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

from app.features.cars.seeders import SAMPLE_CAR_CSV, SAMPLE_CAR_TITLE
from tests.selenium_support import close_driver, get_host_for_selenium_testing, initialize_driver

pytestmark = pytest.mark.e2e


def open_seeded_car_result(driver):
    link = driver.find_element(By.LINK_TEXT, SAMPLE_CAR_TITLE)
    if not link.is_displayed():
        return False
    link.click()
    return True


def test_seeded_car_csv_can_be_found_previewed_and_downloaded():
    driver = initialize_driver()
    try:
        host = get_host_for_selenium_testing()
        driver.get(f"{host}/explore")
        wait = WebDriverWait(driver, 20)
        search = wait.until(EC.element_to_be_clickable((By.ID, "query")))
        Select(driver.find_element(By.ID, "dataset_type")).select_by_value("car_data_set")
        search.send_keys("nonexistent-car-fixture")
        wait.until(EC.text_to_be_present_in_element((By.ID, "results_number"), "0 datasets found"))
        search.clear()
        search.send_keys(SAMPLE_CAR_CSV.name)
        wait.until(EC.text_to_be_present_in_element((By.ID, "results_number"), "1 dataset found"))
        WebDriverWait(driver, 20, ignored_exceptions=(StaleElementReferenceException,)).until(open_seeded_car_result)

        preview = wait.until(EC.visibility_of_element_located((By.ID, "csv-preview")))
        rows = preview.find_elements(By.CSS_SELECTOR, "tbody tr")
        assert len(rows) == 4
        assert {row.find_elements(By.TAG_NAME, "td")[8].text for row in rows} == {
            "gasolina",
            "diésel",
            "eléctrico",
            "híbrido",
        }

        link = driver.find_element(By.LINK_TEXT, "Download CSV")
        download = driver.execute_async_script(
            """
            const [href, done] = arguments;
            fetch(href).then(async response => done({
                status: response.status,
                filename: response.headers.get('Content-Disposition'),
                bytes: Array.from(new Uint8Array(await response.arrayBuffer()))
            })).catch(error => done({error: String(error)}));
            """,
            link.get_attribute("href"),
        )
        assert download["status"] == 200, download
        assert "attachment" in download["filename"]
        assert SAMPLE_CAR_CSV.name in download["filename"]
        assert bytes(download["bytes"]) == SAMPLE_CAR_CSV.read_bytes()
    finally:
        close_driver(driver)
