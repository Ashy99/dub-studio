# Build with the pinned environment in build.ps1. Keep the model weights in the user cache.
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules, copy_metadata
from importlib.metadata import distributions
from pathlib import Path
import sys

datas = [('web','web')]
datas += [(str(p), 'demo') for p in Path('demo').iterdir()
          if p.is_file() and p.suffix in {'.wav', '.mp4', '.json', '.md'}]
for dist in distributions():
    for file in dist.files or ():
        if '__pycache__' in file.parts or '.dist-info/' not in str(file).replace('\\','/'):
            continue
        if file.name.lower().startswith(('license','copying','notice','authors')):
            source = Path(dist.locate_file(file))
            if source.is_file():
                datas.append((str(source), str(Path('licenses') / dist.metadata['Name'] / Path(file).parent)))
python_license=Path(sys.base_prefix)/'LICENSE.txt'
if python_license.exists(): datas.append((str(python_license), 'licenses/Python'))
for package in ('faster_whisper','yt_dlp_ejs','tokenizers'):
    datas += collect_data_files(package)
for package in ('yt-dlp','yt-dlp-ejs','huggingface-hub','tokenizers','sherpa-onnx','sherpa-onnx-core','ctranslate2','faster-whisper'):
    datas += copy_metadata(package)
binaries = collect_dynamic_libs('sherpa_onnx') + collect_dynamic_libs('ctranslate2')
hidden=['sherpa_onnx.lib._sherpa_onnx','yt_dlp_ejs','faster_whisper','tkinter.filedialog']
# yt-dlp selects extractors dynamically, even with its lazy loader.
hidden += collect_submodules('yt_dlp.extractor')
a=Analysis(['app.py'],pathex=['.'],binaries=binaries,datas=datas,hiddenimports=hidden,
           excludes=['playwright','pytest','matplotlib','torch','tensorflow','transformers','pandas','IPython','jupyter'])
pyz=PYZ(a.pure)
exe=EXE(pyz,a.scripts,[],exclude_binaries=True,name='DubStudio',debug=False,strip=False,upx=False,
        console=False,disable_windowed_traceback=False,icon='studio.ico')
coll=COLLECT(exe,a.binaries,a.datas,strip=False,upx=False,name='DubStudio')
