from pathlib import Path
from huggingface_hub import hf_hub_download
from config.memory_settings import MemorySettings
import shutil

def main():
    p=Path(MemorySettings.from_env().model_dir); p.mkdir(parents=True,exist_ok=True)
    for name in ('model.onnx','tokenizer.json'):
        src=hf_hub_download('intfloat/multilingual-e5-small',filename='onnx/'+name)
        shutil.copyfile(src,p/name)
    print('Modello disponibile in',p)
if __name__=='__main__': main()
