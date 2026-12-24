from __future__ import annotations
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

from ..chat_persona import BUILTIN_PERSONA

def utc_now(): return datetime.now(timezone.utc).isoformat()

def _safe_float(v, default, lo=None, hi=None):
    """容错数值解析：配置被手改/损坏时回退默认值而不是抛异常。"""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    if lo is not None: x = max(lo, x)
    if hi is not None: x = min(hi, x)
    return x

def _safe_int(v, default, lo=None, hi=None):
    try:
        x = int(float(v))
    except (TypeError, ValueError):
        return default
    if lo is not None: x = max(lo, x)
    if hi is not None: x = min(hi, x)
    return x

@dataclass
class ProviderConfig:
    provider_id: str
    name: str='DeepSeek'; base_url: str='https://api.deepseek.com'; chat_path: str='/v1/chat/completions'; model: str='deepseek-v4-flash'; api_key_ref: str=''; api_key: str=''; timeout: float=60.0; temperature: float=0.7; max_tokens: int=2048; verify_ssl: bool=True
    # 接口格式：auto（默认，按地址判断——api.anthropic.com 走 Claude 通道，其余 OpenAI 兼容）/
    # openai / anthropic（经网关访问 Claude 时显式指定）。见 pet/chat/anthropic_provider.py
    api_format: str='auto'
    # 思考力度（仅 Claude 通道）：low / medium / high / xhigh / max。越高想得越深、越慢、越贵。
    effort: str='medium'
    # 这次请求要挂的 MCP 服务器（含 Token）。只在发送前由 Config.resolve_mcp_servers 填上，
    # 不属于持久配置：to_dict 永远不写它。见 pet/chat/connectors.py
    mcp_servers: list=field(default_factory=list)
    # 这次请求要带的客户端工具（本地知识库，见 pet/chat/knowledge_base.py）。同样只在发送前
    # 由 Config.resolve_client_tools 填上，不落盘。
    client_tools: Any=None
    @classmethod
    def from_dict(cls,pid,raw):
        c = cls(str(pid), str(raw.get('name', pid)), str(raw.get('base_url', 'https://api.deepseek.com')), str(raw.get('chat_path', '/v1/chat/completions')), str(raw.get('model', 'deepseek-v4-flash')), str(raw.get('api_key_ref', f'provider/{pid}')), str(raw.get('api_key', '')), _safe_float(raw.get('timeout', 60), 60.0, lo=1.), _safe_float(raw.get('temperature', .7), 0.7, lo=0., hi=2.), _safe_int(raw.get('max_tokens', 2048), 2048, lo=1), verify_ssl=bool(raw.get('verify_ssl', True)))
        fmt=str(raw.get('api_format','auto') or 'auto').strip().lower(); c.api_format=fmt if fmt in ('auto','openai','anthropic') else 'auto'
        eff=str(raw.get('effort','medium') or 'medium').strip().lower(); c.effort=eff if eff in ('low','medium','high','xhigh','max') else 'medium'
        return c
    def to_dict(self,include_secret=True):
        tools,self.client_tools=self.client_tools,None      # asdict 会深拷贝字段：先摘掉运行期对象
        try: d=asdict(self)
        finally: self.client_tools=tools
        for key in ('provider_id','mcp_servers','client_tools'): d.pop(key,None)
        if not include_secret: d.pop('api_key',None)
        return d

@dataclass
class ChatSettings:
    enabled: bool=True; active_provider: str='openai-main'; default_system_prompt: str=BUILTIN_PERSONA; history_message_limit: int=40; history_char_limit: int=24000; providers: dict[str,ProviderConfig]=field(default_factory=dict)
    # 人设清空 = 用内置的那一段（from_dict）；这几项在配置全景「人设与我」里改，见 pet/chat_persona.py
    # GitHub 连接器开关（默认关）；Token 在系统钥匙串里。见 pet/chat/connectors.py
    github_connector: bool=False
    # 「关于我」：用户写给肥鱼的说明（是谁、知识库在哪）。对话时追加在人设后面，
    # 不随人设来源变化。见 PromptBuilder.build_messages
    about_user: str=''
    # 对话时读个人知识库的本机克隆（哪个目录是「GitHub 与知识库」那组的 repo_dir）。见 pet/chat/knowledge_base.py
    knowledge_base_enabled: bool=False
    @classmethod
    def defaults(cls):
        p=ProviderConfig('openai-main'); return cls(providers={p.provider_id:p})
    @classmethod
    def from_dict(cls,raw):
        raw=raw if isinstance(raw,dict) else {}; d=cls.defaults(); pr=raw.get('providers') if isinstance(raw.get('providers'),dict) else {}
        providers={str(k):ProviderConfig.from_dict(k,v) for k,v in pr.items() if isinstance(v,dict)} or d.providers
        active=str(raw.get('active_provider',next(iter(providers)))); active=active if active in providers else next(iter(providers))
        return cls(bool(raw.get('enabled',True)),active,str(raw.get('default_system_prompt') or '').strip() or d.default_system_prompt,_safe_int(raw.get('history_message_limit',40),40,lo=1),_safe_int(raw.get('history_char_limit',24000),24000,lo=100),providers,bool(raw.get('github_connector',False)),str(raw.get('about_user','') or '').strip(),bool(raw.get('knowledge_base_enabled',False)))
    def to_dict(self,include_secrets=True):
        return {'enabled':self.enabled,'github_connector':self.github_connector,'about_user':self.about_user,'knowledge_base_enabled':self.knowledge_base_enabled,'active_provider':self.active_provider,'default_system_prompt':self.default_system_prompt,'history_message_limit':self.history_message_limit,'history_char_limit':self.history_char_limit,'providers':{k:v.to_dict(include_secrets) for k,v in self.providers.items()}}
    @property
    def active_config(self): return self.providers[self.active_provider]

@dataclass
class ChatMessage:
    role: str; content: str; created_at: str=field(default_factory=utc_now); message_id: str=field(default_factory=lambda:uuid.uuid4().hex)
    def to_dict(self): return asdict(self)
    @classmethod
    def from_dict(cls,raw): return cls(str(raw.get('role','user')),str(raw.get('content','')),str(raw.get('created_at',utc_now())),str(raw.get('message_id',uuid.uuid4().hex)))

@dataclass
class ChatSession:
    session_id: str; character_id: str; provider_id: str; system_prompt: str; messages: list[ChatMessage]=field(default_factory=list); created_at: str=field(default_factory=utc_now); updated_at: str=field(default_factory=utc_now); custom_title: str=''; pinned: bool=False
    @classmethod
    def create(cls,character_id,provider_id,system_prompt): return cls(uuid.uuid4().hex,character_id,provider_id,system_prompt)
    def to_dict(self): return {'session_id':self.session_id,'character_id':self.character_id,'provider_id':self.provider_id,'system_prompt':self.system_prompt,'created_at':self.created_at,'updated_at':self.updated_at,'title':self.custom_title,'pinned':self.pinned,'messages':[m.to_dict() for m in self.messages]}
    @classmethod
    def from_dict(cls,raw): return cls(str(raw['session_id']),str(raw['character_id']),str(raw.get('provider_id','')),str(raw.get('system_prompt','')),[ChatMessage.from_dict(x) for x in raw.get('messages',[]) if isinstance(x,dict)],str(raw.get('created_at',utc_now())),str(raw.get('updated_at',utc_now())),str(raw.get('title',raw.get('custom_title',''))),bool(raw.get('pinned',False)))

    @property
    def title(self):
        """Upstream-compatible alias while modern UI keeps custom_title."""
        return self.custom_title

    @title.setter
    def title(self, value):
        self.custom_title = str(value or '')

class SecretStore:
    SERVICE_NAME='big-fat-fish'
    # 2026-10-11 改名前的钥匙串服务名：新名字下读不到时回这里找，找到就抄到新名字下。
    # 旧条目不删——回滚到旧版本时还读得到。
    LEGACY_SERVICE_NAME='dsh-pet-standalone'
    def __init__(self,service_name=SERVICE_NAME):
        self.service_name=service_name
        try: import keyring
        except Exception: keyring=None
        self._keyring=keyring
    @property
    def available(self): return self._keyring is not None
    def get(self,ref):
        if not self._keyring or not ref: return ''
        try: value=str(self._keyring.get_password(self.service_name,ref) or '')
        except Exception: return ''
        if value or self.service_name!=self.SERVICE_NAME: return value
        try: value=str(self._keyring.get_password(self.LEGACY_SERVICE_NAME,ref) or '')
        except Exception: return ''
        if value:
            try: self._keyring.set_password(self.service_name,ref,value)
            except Exception: pass
        return value
    def set(self,ref,value):
        if not self._keyring or not ref: return False
        try: self._keyring.set_password(self.service_name,ref,value); return True
        except Exception: return False
    def delete(self,ref):
        """删掉这一条；本来就没有也算办成。改名前的那一条一起删，不然下次 get 又会把它抄回来。"""
        if not self._keyring or not ref: return False
        try:
            for name in {self.service_name, self.LEGACY_SERVICE_NAME if self.service_name==self.SERVICE_NAME else self.service_name}:
                if self._keyring.get_password(name,ref) is not None: self._keyring.delete_password(name,ref)
            return True
        except Exception: return False
