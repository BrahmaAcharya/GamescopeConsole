import { useQuery } from "@tanstack/react-query";
import { get } from "../../lib/api";
import { AuditTable } from "../Activity";
import { Card, Loading } from "../../components/ui";

export default function GameActivity({ game }: { game: any }) {
  const q = useQuery({ queryKey: ["activity", game.slug, "all"], queryFn: () => get<any[]>(`/api/games/${game.slug}/activity?limit=500`), refetchInterval: 30000 });
  if (q.isLoading) return <Loading />;
  return <Card title="Everything done on this game" hint="who, when, what -- secrets never recorded"><AuditTable rows={q.data || []} /></Card>;
}
