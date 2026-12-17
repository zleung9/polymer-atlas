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
import {
  Check,
  Copy,
  KeyRound,
  LogOut,
  Mail,
  ShieldAlert,
  UserRound,
  UserRoundPlus,
} from 'lucide-react';
import { apiCall, ApiError, date, useApi } from './api';
import { esc, Modal, State } from './shared';
import './temp-account.css';

interface User {
  email: string;
  scopes: string[];
  temporary?: boolean;
  account_id?: string;
}
interface LoginStatus {
  ready: boolean;
  mode?: string;
  domains: string[];
  message: string;
}
interface IssuedCode {
  email: string;
  login_code: string;
}
type AuthView = 'login' | 'register';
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
  canRegister?: boolean;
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
  const [show, setShow] = useState<AuthView>();
  // Keep the one-time display outside the session subtree that /me refreshes on focus.
  const [issued, setIssued] = useState<IssuedCode>();
  const [link, setLink] = useState(initialLink);
  const [challenge, newChallenge] = useState(0);
  const [generation, newSession] = useState(0);
  const channel = useRef<BroadcastChannel | null>(null);
  const pending = useRef<AbortController | null>(null);
  const location = useLocation();
  const navigate = useNavigate();
  const authRoute = location.pathname === '/login' || location.pathname === '/register';
  const status = useApi<LoginStatus>(!user || authRoute || show ? auth + '/status' : null);
  const canRegister = status.data?.mode === 'temporary' && status.data.ready;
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
      setShow(undefined);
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
    const open = () => setShow('login');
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
    setShow(undefined);
    setLink('');
    if (authRoute) navigate(success ? '/account' : '/dataset', { replace: true });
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
    <Session.Provider value={{ user, loading, canRegister, login: () => setShow('login'), logout }}>
      <Fragment
        key={`${generation}:${user?.account_id || user?.email || ''}:${user?.scopes.join(',') || ''}`}
      >
        {children}
      </Fragment>
      {issued ? (
        <LoginCode
          issued={issued}
          saved={() => {
            setIssued(undefined);
            navigate('/account', { replace: authRoute });
          }}
        />
      ) : (
        !loading &&
        (show || authRoute) && (
          <Login
            key={challenge}
            link={link}
            status={status}
            register={authRoute ? location.pathname === '/register' : show === 'register'}
            switchView={(view) =>
              authRoute ? navigate('/' + view, { replace: true }) : setShow(view)
            }
            initialError={failure}
            close={() => close()}
            done={(u, code) => {
              pending.current?.abort();
              newSession((n) => n + 1);
              setUser(u);
              channel.current?.postMessage('refresh');
              setFailure('');
              if (code) {
                setShow(undefined);
                setLink('');
                setIssued({ email: u.email, login_code: code });
              } else close(true);
            }}
          />
        )
      )}
    </Session.Provider>
  );
}
export function AccountButton() {
  const { user, loading, login, canRegister } = useSession();
  return user ? (
    <Link className="btn account-link" title={user.email} to="/account">
      <UserRound size={16} />
      <span>{user.email.split('@')[0]}</span>
    </Link>
  ) : (
    <div className="account-actions">
      {!loading && canRegister && (
        <Link className="btn" to="/register">
          <UserRoundPlus size={16} />
          注册
        </Link>
      )}
      <button onClick={login} disabled={loading} className="btn primary">
        <UserRound size={16} />
        登录
      </button>
    </div>
  );
}
type AuthDone = (user: User, code?: string) => void;
interface AuthProps {
  register: boolean;
  switchView: (view: AuthView) => void;
  close: () => void;
  done: AuthDone;
}
function Login({
  close,
  done,
  link,
  initialError,
  register,
  switchView,
  status,
}: AuthProps & {
  link: string;
  initialError: string;
  status: ReturnType<typeof useApi<LoginStatus>>;
}) {
  const [token, setToken] = useState(link);
  const [email, setEmail] = useState('');
  const [code, setCode] = useState('');
  const [sent, setSent] = useState(false);
  const [wait, setWait] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(initialError);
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
      <Modal title={register ? '注册 Polymer Atlas' : '登录 Polymer Atlas'} close={close}>
        <div className="stack">
          <p className="dim" role="status">
            {status.loading
              ? '正在检查登录服务…'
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
  if (!token && !sent && status.data?.mode === 'temporary') {
    return <TemporaryAuth {...{ register, switchView, close, done, domains }} />;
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
function TemporaryAuth({
  register,
  switchView,
  close,
  done,
  domains,
}: AuthProps & { domains: string[] }) {
  const [email, setEmail] = useState('');
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const action = register ? '注册' : '登录';
  const supported = domains.map((domain) => '@' + domain).join('、');

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    if (!domains.includes(email.toLowerCase().split('@')[1])) {
      setError(`请使用以 ${supported} 结尾的厦门大学邮箱。`);
      return;
    }
    if (!register && !/^AT-[\w-]{24}$/.test(code)) {
      setError('请填写注册时保存的完整平台登录码，以 AT- 开头，共 27 个字符。');
      return;
    }
    setBusy(true);
    setError('');
    try {
      if (register) {
        const { login_code, ...user } = await apiCall<User & IssuedCode>(
          auth + '/temporary/register',
          'POST',
          { email },
        );
        done(user, login_code);
      } else {
        done(await apiCall<User>(auth + '/temporary/login', 'POST', { email, login_code: code }));
      }
    } catch (e) {
      setError(e instanceof ApiError ? e.message : `${action}请求失败，请检查网络连接后重试。`);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title={`${action} Polymer Atlas`} close={close} locked={busy}>
      <form className="stack temporary-auth" onSubmit={submit} autoComplete="off">
        <p>
          {register
            ? '注册后将生成平台登录码，仅显示一次。请保存好，供以后登录使用。'
            : '使用注册时填写的邮箱和保存的平台登录码登录。'}
        </p>
        <label>
          厦门大学邮箱
          <input
            className="field"
            name="email"
            type="email"
            required
            disabled={busy}
            placeholder={`name@${domains[0]}`}
            autoComplete="username"
            autoCapitalize="none"
            spellCheck={false}
            value={email}
            onChange={(e) => {
              setEmail(e.target.value.trim());
              setError('');
            }}
          />
          <span className="dim">支持 {supported}</span>
        </label>
        {!register && (
          <label>
            平台登录码
            <input
              className="field"
              name="login_code"
              type="password"
              required
              disabled={busy}
              autoComplete="off"
              placeholder="AT- 开头的登录码"
              autoCapitalize="none"
              spellCheck={false}
              value={code}
              onChange={(e) => {
                setCode(e.target.value.trim());
                setError('');
              }}
            />
          </label>
        )}
        <div className="temporary-notice">
          <ShieldAlert size={17} aria-hidden="true" />
          <p>
            邮箱未验证，仅作用户名，不会发送邮件。
            <br />
            内网传输未加密，<strong>请勿使用学校密码。</strong>
          </p>
        </div>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <button
          type="submit"
          className="btn primary"
          disabled={busy || !email || (!register && !code)}
        >
          {register ? <UserRoundPlus size={17} /> : <KeyRound size={17} />}
          {busy ? '处理中…' : action}
        </button>
        <div className="auth-switch dim">
          {register ? '已有账号？' : '还没有账号？'}
          <button
            type="button"
            className="text-btn"
            disabled={busy}
            onClick={() => {
              setCode('');
              setError('');
              switchView(register ? 'login' : 'register');
            }}
          >
            {register ? '去登录' : '去注册'}
          </button>
        </div>
      </form>
    </Modal>
  );
}

function LoginCode({ issued, saved }: { issued: IssuedCode; saved: () => void }) {
  const field = useRef<HTMLInputElement>(null);
  const [copy, setCopy] = useState<'ready' | 'copied' | 'manual'>('ready');
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = true;
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, []);
  async function copyCode() {
    try {
      await navigator.clipboard.writeText(issued.login_code);
      setCopy('copied');
    } catch {
      field.current?.focus();
      field.current?.select();
      setCopy('manual');
    }
  }
  return (
    <Modal title="请保存平台登录码" locked close={() => {}}>
      <div className="login-code stack">
        <p>
          <strong>{issued.email}</strong> 注册成功。以后登录时，请使用此邮箱和下方的平台登录码。
        </p>
        <div className="code-box">
          <input
            className="field"
            ref={field}
            aria-label="平台登录码"
            readOnly
            autoComplete="off"
            spellCheck={false}
            value={issued.login_code}
            onFocus={(e) => e.currentTarget.select()}
            onClick={(e) => e.currentTarget.select()}
          />
          <button type="button" className="btn copy-code" onClick={copyCode}>
            {copy === 'copied' ? <Check size={16} /> : <Copy size={16} />}
            {copy === 'copied' ? '已复制' : '复制登录码'}
          </button>
          <p role="status" className="dim">
            {copy === 'manual'
              ? '无法自动复制。已选中登录码，请手动复制。'
              : '也可以点击登录码全选，手动复制。'}
          </p>
        </div>
        <p className="warn">
          登录码仅显示一次，关闭后无法再次查看。请保存在密码管理器中，切勿分享。
        </p>
        <button type="button" className="btn primary" onClick={saved}>
          我已保存，进入个人账号
        </button>
      </div>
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
          {user.temporary && (
            <>
              <p className="account-id dim">
                账号 ID <code>{user.account_id}</code>
              </p>
              <p className="warn">邮箱未验证，仅作用户名。内网传输未加密，请勿使用学校密码。</p>
            </>
          )}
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
