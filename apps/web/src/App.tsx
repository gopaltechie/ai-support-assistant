import { Headset, LogIn, LogOut, MessageSquarePlus, Shield } from 'lucide-react'
import { useEffect, useState } from 'react'
import { AgentDesk } from '@/components/AgentDesk'
import { ChatView } from '@/components/ChatView'
import { LoginDialog } from '@/components/LoginDialog'
import { Button } from '@/components/ui/button'
import { useChat } from '@/hooks/useChat'
import { useSession } from '@/hooks/useSession'

function useHashRoute() {
  const [hash, setHash] = useState(window.location.hash)
  useEffect(() => {
    const onChange = () => setHash(window.location.hash)
    window.addEventListener('hashchange', onChange)
    return () => window.removeEventListener('hashchange', onChange)
  }, [])
  return hash === '#/agent' ? 'agent' : 'chat'
}

export default function App() {
  const { user, loading, login, logout } = useSession()
  const chat = useChat(user?.username ?? 'anonymous')
  const [loginOpen, setLoginOpen] = useState(false)
  const route = useHashRoute()
  const isStaff = user?.role === 'agent' || user?.role === 'admin'
  const showDesk = route === 'agent' && isStaff

  return (
    <div className="flex h-dvh flex-col bg-background text-foreground">
      <header className="flex items-center justify-between gap-3 border-b px-4 py-2.5">
        <a href="#/" className="flex items-center gap-2 font-semibold">
          <span className="flex size-7 items-center justify-center rounded-lg bg-primary text-primary-foreground">
            <Headset className="size-4" aria-hidden />
          </span>
          Lumio Support
        </a>
        <nav className="flex items-center gap-1.5" aria-label="Account">
          {!showDesk && (
            <>
              <Button variant="ghost" size="sm" onClick={() => chat.newConversation()}>
                <MessageSquarePlus className="size-3.5" /> New chat
              </Button>
              <Button variant="outline" size="sm" onClick={() => void chat.requestHuman()}>
                <Headset className="size-3.5" /> Talk to a human
              </Button>
            </>
          )}
          {isStaff && (
            <Button variant="ghost" size="sm" render={<a href={showDesk ? '#/' : '#/agent'} />}>
              <Shield className="size-3.5" /> {showDesk ? 'Back to chat' : 'Agent desk'}
            </Button>
          )}
          {!loading &&
            (user ? (
              <>
                <span className="hidden px-2 text-sm text-muted-foreground sm:inline">
                  {user.display_name}
                </span>
                <Button variant="ghost" size="sm" onClick={() => void logout()}>
                  <LogOut className="size-3.5" /> Sign out
                </Button>
              </>
            ) : (
              <Button size="sm" onClick={() => setLoginOpen(true)}>
                <LogIn className="size-3.5" /> Sign in
              </Button>
            ))}
        </nav>
      </header>
      <main className="min-h-0 flex-1">
        {showDesk ? <AgentDesk /> : <ChatView user={user} chat={chat} />}
      </main>
      <LoginDialog open={loginOpen} onOpenChange={setLoginOpen} onLogin={login} />
    </div>
  )
}
