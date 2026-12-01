Kit tree checks split their steps over two processes and merge them in
step order (`KIT_TREE_JOBS`, `kit_tree.py --serial`); a part's three print
gates run in one process (`MAKE_ROUND_GATE_BUNDLE=0` restores one each);
kit Sheets are described in two processes (`KIT_SHEET_JOBS`). Every report
is the serial one byte for byte.
