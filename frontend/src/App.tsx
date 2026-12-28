import { useAuth } from "./hooks/useAuth";
import Registration from "./components/Registration";
import ChatWindow from "./components/ChatWindow";
import Header from "./components/Header";
import TrialBanner from "./components/TrialBanner";
import "./index.css";

export default function App() {
  const { user, loading, login, logout, update } = useAuth();

  if (loading) {
    return (
      <div className="loading-screen">
        <h1>TruckMatch</h1>
        <p>Loading...</p>
      </div>
    );
  }

  if (!user) {
    return <Registration onRegistered={login} />;
  }

  return (
    <div className="app">
      <Header user={user} onLogout={logout} />
      {user.trial && <TrialBanner trial={user.trial} />}
      <ChatWindow user={user} onUser={update} />
    </div>
  );
}
