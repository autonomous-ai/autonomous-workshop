"""Run cad/scripts/gen with the #400 colour-block rewrite turned off (pre-#400 bytes)."""
import runpy, sys
S = "/home/loginuserxx/harnesses/autonomous-workshop/src/workshop/make/skills/cad/scripts"
sys.path[:0] = [S, S + "/packages/cadgen/src"]
import cadgen.step_export as se
se.canonicalize_step_style_block = lambda path: False
sys.argv = [S + "/gen"] + sys.argv[1:]
runpy.run_path(S + "/gen", run_name="__main__")
