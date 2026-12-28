import { useState, useEffect, useCallback } from "react";
import type { User } from "../types";
import { getMe } from "../api";

const TOKEN_KEY = "truckmatch_token";

export function useAuth() {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const token = localStorage.getItem(TOKEN_KEY);
    if (!token) {
      setLoading(false);
      return;
    }
    getMe(token)
      .then((u) => setUser({ ...u, token }))
      .catch(() => localStorage.removeItem(TOKEN_KEY))
      .finally(() => setLoading(false));
  }, []);

  const login = useCallback((u: User) => {
    localStorage.setItem(TOKEN_KEY, u.token);
    setUser(u);
  }, []);

  const update = useCallback((u: User) => setUser((old) => ({ ...old, ...u, token: old?.token ?? u.token })), []);

  const logout = useCallback(() => {
    localStorage.removeItem(TOKEN_KEY);
    setUser(null);
  }, []);

  return { user, loading, login, logout, update };
}
