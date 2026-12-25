import json
import struct
import sys
import tempfile
import threading
import unittest
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "plugins/yap-to-product/scripts")
)
import comfy

JOB = "95839a30-f866-4e51-8069-29e55fd09e10"


def png():
    def chunk(kind, data):
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data))
        )

    return (
        comfy.PNG
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0))
        + chunk(b"tEXt", b"prompt\x00private")
        + chunk(b"IDAT", zlib.compress(bytes(25 * 8)))
        + chunk(b"IEND", b"")
    )


class Comfy(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "panels"
        self.graph = {
            "1": {
                "class_type": "CheckpointLoaderSimple",
                "inputs": {"ckpt_name": "model.safetensors"},
            },
            "2": {
                "class_type": "EmptyLatentImage",
                "inputs": {"width": 8, "height": 8, "batch_size": 1},
            },
            "3": {
                "class_type": "CLIPTextEncode",
                "inputs": {"text": "test", "clip": ["1", 1]},
            },
            "4": {
                "class_type": "KSampler",
                "inputs": {"steps": 2, "latent_image": ["2", 0], "model": ["1", 0]},
            },
            "5": {
                "class_type": "VAEDecode",
                "inputs": {"samples": ["4", 0], "vae": ["1", 2]},
            },
            "6": {
                "class_type": "SaveImage",
                "inputs": {"images": ["5", 0], "filename_prefix": "panel"},
            },
        }

    def test_preview_and_modified_graph(self):
        with patch.object(comfy, "fetch") as fetch:
            token = comfy.run(self.graph, self.folder, 1)["approval"]
            self.graph["3"]["inputs"]["text"] = "changed"
            with self.assertRaises(ValueError):
                comfy.run(self.graph, self.folder, 1, token)
            fetch.assert_not_called()
            self.assertFalse(self.folder.exists())

    def test_http_contract(self):
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send(self, data):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(
                    data if isinstance(data, bytes) else json.dumps(data).encode()
                )

            def do_POST(self):
                calls.append(
                    (
                        self.path,
                        json.loads(
                            self.rfile.read(int(self.headers["Content-Length"]))
                        ),
                    )
                )
                self.send({"prompt_id": JOB})

            def do_GET(self):
                calls.append(self.path)
                if self.path.startswith("/history"):
                    self.send(
                        {
                            JOB: {
                                "status": {"status_str": "success", "completed": True},
                                "outputs": {
                                    "6": {
                                        "images": [
                                            {
                                                "filename": "panel_00001_.png",
                                                "type": "output",
                                                "subfolder": "",
                                            }
                                        ]
                                    }
                                },
                            }
                        }
                    )
                else:
                    self.send(png())

        with (
            HTTPServer(("127.0.0.1", 0), Handler) as server,
            patch.object(comfy, "PORT", server.server_port),
        ):
            worker = threading.Thread(
                target=server.serve_forever, args=(0.02,), daemon=True
            )
            worker.start()
            try:
                token = comfy.run(self.graph, self.folder, 3)["approval"]
                info = comfy.run(self.graph, self.folder, 3, token)
                with self.assertRaises(ValueError):
                    comfy.run(self.graph, self.folder, 3, token)
            finally:
                server.shutdown()
                worker.join()
        self.assertEqual(info["prompt_id"], JOB)
        self.assertEqual(
            calls,
            [
                ("/prompt", {"prompt": self.graph}),
                "/history/" + JOB,
                "/view?filename=panel_00001_.png&type=output&subfolder=",
            ],
        )
        image = (self.folder / "panel-03.png").read_bytes()
        self.assertNotIn(b"private", image)
        self.assertEqual(image, comfy.clean_png(image, (8, 8)))

    def test_reject_untrusted_inputs(self):
        for key, field, bad in [
            ("1", "ckpt_name", "bad.pkl"),
            ("2", "batch_size", 2),
            ("4", "steps", 1000),
            ("6", "filename_prefix", "../etc"),
        ]:
            with (
                patch.dict(self.graph[key]["inputs"], {field: bad}),
                self.assertRaises(ValueError),
            ):
                comfy.inspect_graph(self.graph)
        with (
            patch.dict(self.graph["3"], {"class_type": "CustomNode"}),
            self.assertRaises(ValueError),
        ):
            comfy.inspect_graph(self.graph)
        for image in (png()[:-1], png() + b"more", b"<html>oops</html>"):
            with self.assertRaises(ValueError):
                comfy.clean_png(image, (8, 8))
        with self.assertRaises(ValueError):
            comfy.clean_png(png(), (16, 16))

    def test_poll_limit_and_path_rejection(self):
        with (
            patch.object(comfy, "fetch", return_value={}) as fetch,
            patch.object(comfy.time, "sleep"),
            self.assertRaises(TimeoutError),
        ):
            comfy.result(JOB, "6")
        self.assertEqual(fetch.call_count, 60)
        bad = {"filename": "../secret.png", "subfolder": "", "type": "output"}
        response = {
            JOB: {
                "status": {"completed": True, "status_str": "success"},
                "outputs": {"6": {"images": [bad]}},
            }
        }
        with (
            patch.object(comfy, "fetch", return_value=response) as fetch,
            self.assertRaises(ValueError),
        ):
            comfy.result(JOB, "6")
        self.assertEqual(fetch.call_count, 1)
