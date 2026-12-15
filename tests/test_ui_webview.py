import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ui_webview import create_app_window, load_ui_html


class WebviewResourceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="blueiris assets ")
        self.addCleanup(temporary.cleanup)
        self.resources = Path(temporary.name) / "resources"
        self.resources.mkdir()
        self.template = (
            '<html><head><link rel="stylesheet" href="app.css"/></head>'
            '<body><script src="app.js"></script></body></html>'
        )
        (self.resources / "index.html").write_text(self.template, encoding="utf-8-sig")
        (self.resources / "app.css").write_text("body { color: red; }", encoding="utf-8")
        (self.resources / "app.js").write_text('window.example = "Weather: 12°C";', encoding="utf-8")

    def test_page_has_styles_and_script_without_relative_asset_requests(self):
        html = load_ui_html(self.resources)
        self.assertIn("<style>\nbody { color: red; }\n</style>", html)
        self.assertIn('<script>\nwindow.example = "Weather: 12°C";\n</script>', html)
        self.assertNotIn('href="app.css"', html)
        self.assertNotIn('src="app.js"', html)
        self.assertNotIn("\ufeff", html)

    def test_missing_stylesheet_fails_before_window_is_created(self):
        (self.resources / "app.css").unlink()
        controller = Mock()
        controller.paths.resources_dir = self.resources
        with patch("ui_webview.webview.create_window") as create_window:
            with self.assertRaises(FileNotFoundError):
                create_app_window(controller)
            create_window.assert_not_called()

    def test_changed_template_cannot_silently_omit_styles(self):
        (self.resources / "index.html").write_text("<html></html>", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "app.css"):
            load_ui_html(self.resources)

    def test_production_window_receives_self_contained_html(self):
        controller = Mock()
        controller.paths.resources_dir = self.resources
        with patch("ui_webview.webview.create_window") as create_window:
            window = create_app_window(controller, hidden=True)
        self.assertIs(window, create_window.return_value)
        options = create_window.call_args.kwargs
        self.assertNotIn("url", options)
        self.assertIn("body { color: red; }", options["html"])
        self.assertIn('window.example = "Weather: 12°C";', options["html"])

    def test_repository_assets_use_the_production_loader(self):
        resources = Path(__file__).resolve().parents[1] / "resources"
        html = load_ui_html(resources)
        self.assertIn((resources / "app.css").read_text(encoding="utf-8"), html)
        self.assertIn((resources / "app.js").read_text(encoding="utf-8"), html)


if __name__ == "__main__":
    unittest.main()
