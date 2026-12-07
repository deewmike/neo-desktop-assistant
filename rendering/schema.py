import math
import re
from pydantic import BaseModel, ConfigDict, Field, model_validator
from typing import Literal

class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)

class Object3D(Strict):
    id: str = Field(pattern=r'^[A-Za-z0-9_-]{1,40}$')
    geometry: Literal['box','sphere','cylinder','cone','torus','plane','asset']
    asset_id: str | None = Field(default=None, max_length=100)
    color: str | None = Field(default=None, pattern=r'^#[0-9a-fA-F]{6}$')
    position: tuple[float,float,float] = (0,0.5,0)
    rotation: tuple[float,float,float] = (0,0,0)
    size: tuple[float,float,float] = (1,1,1)
    spin: float = Field(default=0, ge=-5, le=5)
    @model_validator(mode='after')
    def limits(self):
        if any(abs(x)>100 for x in self.position+self.rotation) or any(not 0.02<=x<=30 for x in self.size):
            raise ValueError('Trasformazione fuori limite')
        if (self.geometry=='asset') != bool(self.asset_id):
            raise ValueError('asset_id obbligatorio solo per asset')
        return self

class Series(Strict):
    name: str = Field(max_length=100)
    x: list[float|str] = Field(min_length=1,max_length=500)
    y: list[float] = Field(min_length=1,max_length=500)
    @model_validator(mode='after')
    def limits(self):
        if len(self.x)!=len(self.y) or any(isinstance(v,str) and len(v)>100 for v in self.x):
            raise ValueError('Dati non validi')
        return self

class Document(Strict):
    kind: Literal['3d','chart','diagram','formula','empty']
    title: str = Field(default='Workspace NEO',max_length=140)
    objects: list[Object3D] = Field(default_factory=list,max_length=40)
    chart_type: Literal['line','bar','scatter'] = 'line'
    series: list[Series] = Field(default_factory=list,max_length=8)
    source: str = Field(default='',max_length=4000)
    @model_validator(mode='after')
    def valid(self):
        if len({o.id for o in self.objects})!=len(self.objects): raise ValueError('ID duplicati')
        if self.kind=='3d' and not self.objects: raise ValueError('Scena vuota')
        if self.kind=='chart' and not self.series: raise ValueError('Grafico vuoto')
        if self.kind in ('formula','diagram') and not self.source.strip(): raise ValueError('Contenuto vuoto')
        if self.kind=='diagram' and ('%%{' in self.source or re.search(r'(?im)^\s*(click|style|classDef|linkStyle)\b',self.source) or '<' in self.source or '>' in self.source.replace('-->','').replace('->>','').replace('->','').replace('=>','').replace('-.->','')):
            raise ValueError('Direttive, HTML o collegamenti non ammessi')
        return self
