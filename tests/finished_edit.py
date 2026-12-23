"""Finished edits (a face plus captions or graphics) wait for a look; raw takes, screens and photos still file by themselves."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from core.autotag import ask_if_edited as f
sure = {'auto': True, 'folder': 'a/b'}; text = 'five ways to keep your app safe, saved for later'
rec = lambda kind='Videos', faces=1, ocr=text: {'kind': kind, 'faces': faces, 'ocr': ocr}
assert f(sure, rec())['auto'] is False and sure['auto'] is True
assert f(sure, rec(ocr='EXIT  '))['auto'] and f(sure, rec(faces=0))['auto'] and f(sure, rec(kind='Photos'))['auto']
assert f(None, rec()) is None
print('FINISHED EDIT OK')
