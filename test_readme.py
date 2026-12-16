"""The README's examples, built and run as printed.

Its first C program called a function it did not declare and did not
compile (2026-12-16): the version that had been tried was not the version
that was published. So the text of the README is what is tried here.
"""

import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
C_SOURCES = [os.path.join(HERE, f) for f in
             ("flog.c", "flog_msg_id.c", "flog_string.c", "flog_output_stdio.c")]


def blocks(language):
	with open(os.path.join(HERE, "README.md"), encoding="utf-8") as f:
		return re.findall(r"^```" + language + r"\n(.*?)^```", f.read(), re.S | re.M)


class readme(unittest.TestCase):
	def setUp(self):
		scratch = tempfile.TemporaryDirectory()
		self.addCleanup(scratch.cleanup)
		self.d = scratch.name

	def write(self, name, text):
		path = os.path.join(self.d, name)
		with open(path, "w", encoding="utf-8") as f:
			f.write(text)
		return path

	def run_ok(self, command, **kw):
		r = subprocess.run(command, capture_output=True, text=True, timeout=60, **kw)
		self.assertEqual(r.returncode, 0, r.stderr)
		return r.stderr

	def test_c(self):
		library, program = blocks("c")
		out = os.path.join(self.d, "c")
		self.run_ok(["gcc", "-Wall", "-Werror", "-I" + HERE, self.write("lib.c", library),
		             self.write("main.c", program), *C_SOURCES, "-o", out])
		said = self.run_ok([out])
		self.assertIn("app/ui] starting", said)
		self.assertIn("app/store] Warning: cannot open /var/lib/app/store, starting empty", said)

	def test_cpp(self):
		program, = [b for b in blocks("cpp") if "int main" in b]
		out = os.path.join(self.d, "cpp")
		self.run_ok(["g++", "-std=c++17", "-Wall", "-Werror", "-I" + HERE, self.write("main.cpp", program),
		             os.path.join(HERE, "cpp/flog.cpp"), "-o", out])
		self.assertEqual(self.run_ok([out]), "[app/net/link] link eth0 down\n")

	def test_python(self):
		program, = blocks("python")
		env = dict(os.environ, PYTHONPATH=os.path.join(HERE, "py"), PYTHONDONTWRITEBYTECODE="1")
		self.assertEqual(self.run_ok([sys.executable, self.write("main.py", program)], env=env),
		                 "[app/net] link eth0 down\n")


if __name__ == "__main__":
	unittest.main()
