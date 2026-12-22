"""Build the site's two landing pages. Run: python3 landing/build.py <output folder>"""
import os, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
if len(sys.argv) != 2:
    sys.exit('No output folder given. Run: python3 landing/build.py <output folder>')
out = sys.argv[1]
os.makedirs(out, exist_ok=True)
for page, name in (('main', 'index.html'), ('security', 'security.html')):
    subprocess.run([sys.executable, os.path.join(here, page, 'build.py'), os.path.join(out, name)], check=True)
