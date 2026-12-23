# SPDX-License-Identifier: Apache-2.0
"""Exercise the published assets under a project URL in headless Firefox."""

import shutil
import tempfile
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.firefox.service import Service
from selenium.webdriver.support.ui import WebDriverWait

BUILD = Path(__file__).resolve().parents[1] / "build"


def check(driver, url, work):
    driver.set_window_size(1376, 930)
    driver.get(url)
    wait = WebDriverWait(driver, 10)

    def find(name):
        return driver.find_element(By.ID, name)

    wait.until(lambda _: find("filename").text == "fibonacci.crs")
    assert find("guide").is_displayed()
    assert driver.switch_to.active_element == find("input")
    driver.switch_to.active_element.send_keys("ggA!", Keys.ESCAPE, ":w", Keys.ENTER)
    first = work / "fibonacci.crs"
    wait.until(
        lambda _: first.exists()
        and first.read_bytes().startswith(b"// Fibonacci numbers in Crust!\n")
    )
    find("theme").click()
    assert driver.find_element(By.TAG_NAME, "html").get_attribute("class") == "light"
    find("toggle").click()
    assert not find("guide").is_displayed()
    source = work / "source" / "example.txt"
    source.parent.mkdir()
    source.write_bytes("one two\r\nαβ\r\n<img src=x>\r\n".encode())
    find("file").send_keys(str(source))
    wait.until(lambda _: find("filename").text == source.name)
    assert not find("screen").find_elements(By.TAG_NAME, "img")
    driver.switch_to.active_element.send_keys(
        "cwCrusß", Keys.BACKSPACE, "t", Keys.DELETE, Keys.ESCAPE
    )
    assert find("modified").is_displayed()
    find("back").click()
    assert not find("modified").is_displayed()
    find("forward").click()
    find("download").click()
    second = work / source.name
    wait.until(
        lambda _: second.exists()
        and second.read_bytes() == source.read_bytes().replace(b"one ", b"Crust")
    )
    find("create").click()
    driver.set_window_size(470, 850)
    driver.switch_to.active_element.send_keys("ihello", Keys.ESCAPE, ":new", Keys.ENTER)
    assert len(driver.find_elements(By.CLASS_NAME, "pane")) == 2
    assert "hello" in find("screen").text
    driver.switch_to.active_element.send_keys(":qa!", Keys.ENTER)
    assert find("empty").is_displayed()
    find("restart").click()
    assert driver.find_element(By.ID, "filename").text == "untitled.txt"
    print("Firefox passed local open, editing, downloads, splits and project URL loading")


def main():
    executable = shutil.which("geckodriver")
    if not executable:
        raise SystemExit("Install geckodriver and Firefox to run this test.")
    with tempfile.TemporaryDirectory(dir=BUILD) as directory:
        work = Path(directory)
        shutil.copytree(BUILD / "crvim-web", work / "site/project")
        handler = partial(SimpleHTTPRequestHandler, directory=work / "site")
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            options = webdriver.FirefoxOptions()
            options.add_argument("-headless")
            options.set_preference("browser.download.folderList", 2)
            options.set_preference("browser.download.dir", str(work))
            options.set_preference(
                "browser.helperApps.neverAsk.saveToDisk", "application/octet-stream"
            )
            try:
                with webdriver.Firefox(
                    service=Service(executable_path=executable), options=options
                ) as driver:
                    check(driver, f"http://127.0.0.1:{server.server_port}/project/", work)
            finally:
                server.shutdown()


if __name__ == "__main__":
    main()
