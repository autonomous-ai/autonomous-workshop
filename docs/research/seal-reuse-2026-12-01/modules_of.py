"""Run a tool script in this process and list every repo source file it loaded (sys.modules + runpy'd files)."""
import atexit, json, os, runpy, sys
REPO = "/home/loginuserxx/harnesses/autonomous-workshop/"
tool = sys.argv[1]
sys.argv = [tool] + sys.argv[2:]
opened = set()
def hook(event, args):
    if event == "open" and isinstance(args[0], str) and args[0].startswith(REPO) and args[0].endswith(".py"):
        opened.add(args[0])
sys.addaudithook(hook)
def dump():
    files = {getattr(m, "__file__", None) for m in list(sys.modules.values())}
    files = sorted({f for f in files if f and f.startswith(REPO)} | opened)
    with open(os.environ["MODULES_OUT"], "w") as fh:
        json.dump([f[len(REPO):] for f in files], fh, indent=0)
atexit.register(dump)
runpy.run_path(tool, run_name="__main__")
