import type { User } from "../types";

interface Props {
  user: User;
  onLogout: () => void;
}

export default function Header({ user, onLogout }: Props) {
  const roleLabel = user.role === "load_provider" ? "Load Provider" : "Vehicle Provider";

  return (
    <header className="app-header">
      <div className="header-brand">
        <h1>TruckMatch</h1>
      </div>
      <div className="header-user">
        <span className="user-name">{user.name}</span>
        {user.company && <span className="user-company">{user.company}</span>}
        <span className={`role-badge ${user.role}`}>{roleLabel}</span>
        <button className="logout-btn" onClick={onLogout}>Logout</button>
      </div>
    </header>
  );
}
