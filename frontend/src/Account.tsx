import {
  Fragment,
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { Check, Copy, KeyRound, LogOut, Mail, UserRound } from 'lucide-react';
import { apiCall, ApiError, date, useApi } from './api';
import { esc, Modal, State } from './shared';

interface User {
  email: string;
  scopes: string[];
}
interface LoginStatus {
  ready: boolean;
  domains: string[];
  message: string;
}
interface Token {
  id: string;
  name: string;
  prefix: string;
  scopes: string[];
  created_at: string;
  last_used_at?: string;
  revoked_at?: string;
  expires_at?: string;
}
const auth = '/api/v1/auth';
const Session = createContext<{
  user?: User;
  loading: boolean;
  login: () => void;
  logout: () => Promise<void>;
}>({ loading: true, login: () => {}, logout: async () => {} });
export const useSession = () => useContext(Session);
// Remove the one-time secret before the router or any analytics can retain it.
function readLink() {
  if (location.pathname !== '/login') return '';
  const token = new URLSearchParams(location.hash.slice(1)).get('token') || '';
  if (location.hash) history.replaceState(history.state, '', location.pathname);
  return token;
}
let initialLink = readLink();
export function SessionProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User>();
  const [loading, setLoading] = useState(true);
  const [show, setShow] = useState(false);
  const [link, setLink] = useState(initialLink);
  const [challenge, newChallenge] = useState(0);
  const [generation, newSession] = useState(0);
  const channel = useRef<BroadcastChannel | null>(null);
  const pending = useRef<AbortController | null>(null);
  const location = useLocation();
  const navigate = useNavigate();
  const [failure, setFailure] = useState('');
  useEffect(() => {
    initialLink = '';
    const refresh = async () => {
      pending.current?.abort();
      const controller = new AbortController();
      pending.current = controller;
      try {
        const current = await apiCall<User>(auth + '/me', 'GET', undefined, controller.signal);
        if (!controller.signal.aborted) {
          setUser(current);
          setFailure('');
        }
      } catch (e) {
        if (!controller.signal.aborted) {
          setUser(undefined);
          if (!(e instanceof ApiError && e.status === 401))
            setFailure('登录服务暂不可用，请稍后重试。');
        }
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    };
    const changed = () => {
      setUser(undefined);
      setShow(false);
      setLink('');
      newSession((n) => n + 1);
      void refresh();
    };
    if ('BroadcastChannel' in window) {
      channel.current = new BroadcastChannel('polymer-atlas-session');
      channel.current.onmessage = changed;
    }
    const hash = () => {
      const next = readLink();
      if (next) {
        setLink(next);
        newChallenge((n) => n + 1);
      }
    };
    void refresh();
    const open = () => setShow(true);
    window.addEventListener('atlas-login', open);
    window.addEventListener('hashchange', hash);
    window.addEventListener('focus', refresh);
    window.addEventListener('pageshow', refresh);
    window.addEventListener('atlas-session-expired', changed);
    return () => {
      pending.current?.abort();
      channel.current?.close();
      window.removeEventListener('atlas-login', open);
      window.removeEventListener('hashchange', hash);
      window.removeEventListener('focus', refresh);
      window.removeEventListener('pageshow', refresh);
      window.removeEventListener('atlas-session-expired', changed);
    };
  }, []);
  function close(success = false) {
    setShow(false);
    setLink('');
    if (location.pathname === '/login')
      navigate(success ? '/account' : '/dataset', { replace: true });
  }
  async function logout() {
    try {
      await apiCall(auth + '/logout', 'POST');
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 401)) throw e;
    }
    pending.current?.abort();
    setUser(undefined);
    channel.current?.postMessage('refresh');
    navigate('/dataset', { replace: true });
  }
  return (
    <Session.Provider value={{ user, loading, login: () => setShow(true), logout }}>
      <Fragment key={`${generation}:${user?.email || ''}:${user?.scopes.join(',') || ''}`}>
        {children}
      </Fragment>
      {!loading && (show || location.pathname === '/login') && (
        <Login
          key={challenge}
          link={link}
          initialError={failure}
          close={() => close()}
          done={(u) => {
            pending.current?.abort();
            newSession((n) => n + 1);
            setUser(u);
            channel.current?.postMessage('refresh');
            setFailure('');
            close(true);
          }}
        />
      )}
    </Session.Provider>
  );
}
export function AccountButton() {
  const { user, loading, login } = useSession();
  return user ? (
    <Link className="btn account-link" title={user.email} to="/account">
      <UserRound size={16} />
      <span>{user.email.split('@')[0]}</span>
    </Link>
  ) : (
    <button onClick={login} disabled={loading} className="btn primary">
      <UserRound size={16} />
      登录
    </button>
  );
}
function Login({
  close,
  done,
  link,
  initialError,
}: {
  close: () => void;
  done: (u: User) => void;
  link: string;
  initialError: string;
}) {
  const [token, setToken] = useState(link);
  const [email, setEmail] = useState('');
  const [code, setCode] = useState('');
  const [sent, setSent] = useState(false);
  const [wait, setWait] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(initialError);
  const status = useApi<LoginStatus>(token || sent ? null : auth + '/status');
  const domains = status.data?.domains ?? [];
  const canSend = status.data?.ready === true && domains.length > 0;
  useEffect(() => {
    if (wait > 0) {
      const t = setTimeout(() => setWait(wait - 1), 1000);
      return () => clearTimeout(t);
    }
  }, [wait]);
  async function submit(event: FormEvent, resend = false) {
    event.preventDefault();
    if (busy || (!token && !sent && !canSend)) return;
    setBusy(true);
    setError('');
    try {
      if (token || (sent && !resend))
        done(await apiCall<User>(auth + '/verify', 'POST', token ? { token } : { email, code }));
      else {
        const r = await apiCall<{ retry_after: number }>(auth + '/start', 'POST', { email });
        setWait(r.retry_after);
        setSent(true);
        setCode('');
      }
    } catch (e) {
      setError((e as Error).message);
      if (token && e instanceof ApiError && e.status < 500) setToken('');
    } finally {
      setBusy(false);
    }
  }
  if (!token && !sent && !canSend) {
    return (
      <Modal title="登录 Polymer Atlas" close={close}>
        <div className="stack">
          <p className="dim" role="status">
            {status.loading
              ? '正在检查邮箱登录服务…'
              : status.data?.message || '暂时无法检查登录服务。你仍可浏览数据目录和部分样本。'}
          </p>
          {!status.loading && (
            <div className="line">
              <button className="btn" type="button" onClick={status.retry}>
                重新检查
              </button>
              <button className="btn primary" type="button" onClick={close}>
                继续浏览
              </button>
            </div>
          )}
        </div>
      </Modal>
    );
  }
  return (
    <Modal title="登录 Polymer Atlas" close={close} locked={busy}>
      <form className="stack" onSubmit={submit}>
        <p className="dim">
          {token
            ? '确认使用邮件中的一次性链接登录。'
            : sent
              ? '请打开厦门大学邮箱中的一次性登录链接，或在下方输入六位验证码。有效期为 10 分钟。'
              : `使用厦门大学邮箱免密登录，支持 ${domains.map((d) => '@' + d).join('、')}。首次验证后自动注册。`}
        </p>
        {!token && (
          <>
            <label>
              邮箱地址
              <input
                className="field"
                required
                autoComplete="email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value.trim())}
                disabled={sent || busy}
                placeholder={sent ? undefined : `name@${domains[0]}`}
              />
            </label>
            {sent && (
              <>
                <label>
                  邮件验证码
                  <input
                    className="field otp"
                    required
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    autoFocus
                    pattern="[0-9]{6}"
                    maxLength={6}
                    value={code}
                    onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))}
                  />
                </label>
                <div className="line">
                  <button
                    type="button"
                    className="text-btn"
                    disabled={busy}
                    onClick={() => {
                      setSent(false);
                      setCode('');
                      setWait(0);
                    }}
                  >
                    更换邮箱
                  </button>
                  <button
                    type="button"
                    className="text-btn"
                    disabled={busy || wait > 0}
                    onClick={(e) => submit(e, true)}
                  >
                    {wait ? `${wait} 秒后重发` : '重新发送验证码'}
                  </button>
                </div>
              </>
            )}
          </>
        )}
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <button className="btn primary" disabled={busy || (!token && !sent && !email)}>
          <Mail size={16} />
          {busy ? '处理中…' : token || sent ? '确认登录' : '发送验证码'}
        </button>
      </form>
    </Modal>
  );
}
export function Account() {
  const { user, loading, login, logout } = useSession();
  const list = useApi<{ items: Token[] }>(user ? auth + '/tokens' : null);
  const [name, setName] = useState('');
  const [write, setWrite] = useState(false);
  const [secret, setSecret] = useState('');
  const [copy, setCopy] = useState('复制');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  if (loading) return <State loading />;
  if (!user)
    return (
      <State
        empty={
          <button className="btn primary" onClick={login}>
            登录后管理个人令牌
          </button>
        }
      />
    );
  async function run(job: () => Promise<void>) {
    setBusy(true);
    setError('');
    try {
      await job();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function issue(e: FormEvent) {
    e.preventDefault();
    run(async () => {
      const result = await apiCall<{ token: string }>(auth + '/tokens', 'POST', {
        name: name.trim(),
        scopes: write ? ['read', 'write'] : ['read'],
      });
      setSecret(result.token);
      setName('');
      setWrite(false);
      list.retry();
      setCopy('复制');
    });
  }
  return (
    <section className="account stack">
      <div className="line">
        <div>
          <h1>个人账号</h1>
          <p>{user.email}</p>
        </div>
        <button className="btn" disabled={busy} onClick={() => run(logout)}>
          <LogOut size={16} />
          退出登录
        </button>
      </div>
      <section className="panel stack">
        <h2>
          <KeyRound size={19} /> 个人访问令牌
        </h2>
        <p className="dim">
          供 Python 客户端和本地研究助手使用。请为每个工具单独创建令牌，按需授予权限。
          <a className="text-btn" href="/guide">
            查看文档
          </a>
        </p>
        <form className="line issue-token" onSubmit={issue}>
          <input
            className="field"
            placeholder="令牌名称，例如实验室电脑"
            aria-label="令牌名称"
            required
            maxLength={64}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <select
            aria-label="权限范围"
            value={write ? 'write' : 'read'}
            onChange={(e) => setWrite(e.target.value === 'write')}
          >
            <option value="read">只读</option>
            {user.scopes.includes('write') && <option value="write">读写</option>}
          </select>
          <button className="btn primary" disabled={busy || !name.trim()}>
            创建令牌
          </button>
        </form>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        {secret && (
          <Modal close={() => setSecret('')} title="请立即保存令牌">
            <div className="stack">
              <p>关闭后无法再次查看。请保存在本地凭据管理器中。</p>
              <input
                className="field"
                aria-label="新令牌"
                value={secret}
                readOnly
                onFocus={(e) => e.currentTarget.select()}
              />
              <button
                className="btn"
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(secret);
                    setCopy('已复制');
                  } catch {
                    setCopy('请选中令牌后手动复制');
                  }
                }}
              >
                {copy === '已复制' ? <Check size={15} /> : <Copy size={15} />}
                {copy}
              </button>
              <button className="btn primary" onClick={() => setSecret('')}>
                已保存，关闭
              </button>
            </div>
          </Modal>
        )}
        {list.loading || list.error ? (
          <State {...list} />
        ) : list.data?.items.length ? (
          list.data.items.map((t) => (
            <div className="line token-row" key={t.id}>
              <div>
                <strong>{t.name}</strong> · {t.scopes.includes('write') ? '读写' : '只读'}
                <p className="dim">
                  {t.prefix}… · 创建于 {date(t.created_at)} ·{' '}
                  {t.last_used_at ? `上次使用 ${date(t.last_used_at)}` : '尚未使用'}
                </p>
              </div>
              {t.revoked_at ? (
                <span>已撤销</span>
              ) : (
                <button
                  className="btn danger"
                  disabled={busy}
                  onClick={() => {
                    if (confirm(`确认撤销“${t.name}”？使用此令牌的工具将失去访问权限。`))
                      run(async () => {
                        await apiCall(auth + '/tokens/' + esc(t.id), 'DELETE');
                        list.retry();
                      });
                  }}
                >
                  撤销
                </button>
              )}
            </div>
          ))
        ) : (
          <p className="dim">还没有个人令牌。</p>
        )}
      </section>
    </section>
  );
}
