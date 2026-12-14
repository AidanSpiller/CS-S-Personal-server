// TEST ONLY - never deployed. Drives a fake player and sanity-checks zones against map geometry.
#include <sourcemod>
#include <sdktools>
#include <cstrike>
#undef REQUIRE_PLUGIN
#include <shavit/core>
#include <shavit/zones>
#include <shavit/wr>
#include <shavit/replay-playback>
#include <shavit/checkpoints>
#pragma semicolon 1
#pragma newdecls required

int g_fake, g_roundEnds, g_cmds;

public void OnPluginStart()
{
	RegServerCmd("st_join", Cmd_Join);
	RegServerCmd("st_team", Cmd_Team);
	RegServerCmd("st_say", Cmd_Say);
	RegServerCmd("st_zones", Cmd_Zones);
	RegServerCmd("st_info", Cmd_Info);
	RegServerCmd("st_spawns", Cmd_Spawns);
	RegServerCmd("st_goto", Cmd_Goto);
	RegServerCmd("st_point", Cmd_Point);
	RegServerCmd("st_leave", Cmd_Leave);
	RegServerCmd("st_downloads", Cmd_Downloads);
	RegServerCmd("st_result", Cmd_Result);
	RegServerCmd("st_admin", Cmd_Admin);
	HookEvent("round_end", Event_RoundEnd, EventHookMode_PostNoCopy);
}
public Action OnPlayerRunCmd(int client, int &buttons) { if (client == g_fake) g_cmds++; return Plugin_Continue; }
public void Event_RoundEnd(Event e, const char[] n, bool d) { g_roundEnds++; }

public Action Cmd_Join(int args)
{
	g_fake = CreateFakeClient("SelfTest");
	PrintToServer("st_join client=%d", g_fake);
	return Plugin_Handled;
}
public Action Cmd_Team(int args)
{
	int team = GetCmdArgInt(1);
	ChangeClientTeam(g_fake, team);
	if (team > 1) CS_RespawnPlayer(g_fake);
	PrintToServer("st_team team=%d alive=%d", GetClientTeam(g_fake), IsPlayerAlive(g_fake));
	return Plugin_Handled;
}
public Action Cmd_Say(int args)
{
	char cmd[128]; GetCmdArgString(cmd, sizeof(cmd)); StripQuotes(cmd);
	FakeClientCommandEx(g_fake, "%s", cmd);
	PrintToServer("st_say %s", cmd);
	return Plugin_Handled;
}
public Action Cmd_Info(int args)
{
	float o[3]; int tgt = -1;
	if (g_fake > 0 && IsClientInGame(g_fake)) { GetClientAbsOrigin(g_fake, o); tgt = GetEntPropEnt(g_fake, Prop_Send, "m_hObserverTarget"); }
	char tn[64] = "none"; if (tgt > 0 && tgt <= MaxClients) GetClientName(tgt, tn, sizeof(tn));
	PrintToServer("st_info cmds=%d round_ends=%d pos=%.0f %.0f %.0f team=%d alive=%d watching=%s", g_cmds, g_roundEnds, o[0], o[1], o[2],
		g_fake > 0 ? GetClientTeam(g_fake) : -1, g_fake > 0 ? IsPlayerAlive(g_fake) : false, tn);
	return Plugin_Handled;
}
bool NoPlayers(int ent, int mask) { return ent > MaxClients; }
public Action Cmd_Zones(int args)
{
	int n = Shavit_GetZoneCount();
	PrintToServer("st_zones count=%d", n);
	for (int i = 0; i < n; i++)
	{
		zone_cache_t z; Shavit_GetZone(i, z);
		if (z.iType == Zone_CustomSpawn)
		{
			bool solid = TR_PointOutsideWorld(z.fDestination);
			PrintToServer("  spawn track=%d dest=%.0f %.0f %.0f outside_world=%d", z.iTrack, z.fDestination[0], z.fDestination[1], z.fDestination[2], solid);
			continue;
		}
		// sample a grid: how much of the zone is open air, and is there a floor under it
		int open, total, floor;
		for (int x = 1; x < 6; x++) for (int y = 1; y < 6; y++) for (int h = 1; h < 4; h++)
		{
			float p[3];
			p[0] = z.fCorner1[0] + (z.fCorner2[0] - z.fCorner1[0]) * x / 6.0;
			p[1] = z.fCorner1[1] + (z.fCorner2[1] - z.fCorner1[1]) * y / 6.0;
			p[2] = z.fCorner1[2] + (z.fCorner2[2] - z.fCorner1[2]) * h / 4.0;
			total++;
			if (TR_PointOutsideWorld(p) || (TR_GetPointContents(p) & CONTENTS_SOLID)) continue;
			open++;
			float down[3]; down = p; down[2] = z.fCorner1[2] - 64.0;
			TR_TraceRayFilter(p, down, MASK_PLAYERSOLID, RayType_EndPoint, NoPlayers);
			if (TR_DidHit()) floor++;
		}
		float c[3], e[3], hit[3];
		for (int k = 0; k < 3; k++) c[k] = (z.fCorner1[k] + z.fCorner2[k]) / 2.0;
		e = c; e[2] -= 8000.0;
		TR_TraceRayFilter(c, e, MASK_PLAYERSOLID|MASK_WATER, RayType_EndPoint, NoPlayers); TR_GetEndPosition(hit);
		PrintToServer("    centre %.0f %.0f %.0f, first surface below at z=%.0f (zone bottom %.0f)", c[0], c[1], c[2], hit[2], z.fCorner1[2]);
		PrintToServer("  zone type=%d track=%d data=%d form=%d open=%d/%d floor=%d", z.iType, z.iTrack, z.iData, z.iForm, open, total, floor);
	}
	return Plugin_Handled;
}

bool Stuck(const float p[3], float ground[3])
{
	float mins[3] = {-16.0, -16.0, 0.0}, maxs[3] = {16.0, 16.0, 62.0}, down[3];
	TR_TraceHullFilter(p, p, mins, maxs, MASK_PLAYERSOLID, NoPlayers);
	bool stuck = TR_DidHit();
	down = p; down[2] -= 4000.0;
	TR_TraceHullFilter(p, down, mins, maxs, MASK_PLAYERSOLID, NoPlayers); TR_GetEndPosition(ground);
	return stuck;
}
// every map spawn and custom spawn: would a player be stuck there, how far do they drop, is it in the start zone
public Action Cmd_Spawns(int args)
{
	float g[3], o[3]; int n = Shavit_GetZoneCount();
	zone_cache_t start; bool have;
	for (int i = 0; i < n; i++) { zone_cache_t z; Shavit_GetZone(i, z); if (z.iType == Zone_Start && z.iTrack == 0) { start = z; have = true; } }
	for (int i = 0; i < n; i++)
	{
		zone_cache_t z; Shavit_GetZone(i, z);
		if (z.iType != Zone_CustomSpawn) continue;
		bool st = Stuck(z.fDestination, g);
		PrintToServer("custom spawn %.0f %.0f %.0f stuck=%d lands z=%.0f", z.fDestination[0], z.fDestination[1], z.fDestination[2], st, g[2]);
	}
	int e = -1, shown;
	while ((e = FindEntityByClassname(e, "info_player_counterterrorist")) != -1 && shown < 6)
	{
		GetEntPropVector(e, Prop_Send, "m_vecOrigin", o);
		bool st = Stuck(o, g);
		bool inside = have && o[0] > start.fCorner1[0] && o[0] < start.fCorner2[0] && o[1] > start.fCorner1[1] && o[1] < start.fCorner2[1];
		PrintToServer("map spawn %.0f %.0f %.0f stuck=%d lands z=%.0f in_start_xy=%d", o[0], o[1], o[2], st, g[2], inside); shown++;
	}
	return Plugin_Handled;
}
// st_goto <zonetype> <track> <data> : put the fake player on the floor of that zone; st_goto out: just outside the start
public Action Cmd_Goto(int args)
{
	char a[16]; GetCmdArg(1, a, sizeof(a)); float zero[3];
	int type = StringToInt(a), track = GetCmdArgInt(2), data = GetCmdArgInt(3), n = Shavit_GetZoneCount();
	for (int i = 0; i < n; i++)
	{
		zone_cache_t z; Shavit_GetZone(i, z);
		if (z.iType != type || z.iTrack != track || (data > 0 && z.iData != data)) continue;
		float lo[3], hi[3], c[3], g[3];
		for (int k = 0; k < 3; k++) { lo[k] = z.fCorner1[k] < z.fCorner2[k] ? z.fCorner1[k] : z.fCorner2[k]; hi[k] = z.fCorner1[k] < z.fCorner2[k] ? z.fCorner2[k] : z.fCorner1[k]; }
		if (z.iForm != 0 && z.iEntity > 0) { float m1[3], m2[3], org[3]; GetEntPropVector(z.iEntity, Prop_Send, "m_vecMins", m1); GetEntPropVector(z.iEntity, Prop_Send, "m_vecMaxs", m2); GetEntPropVector(z.iEntity, Prop_Send, "m_vecOrigin", org); for (int k = 0; k < 3; k++) { lo[k] = org[k] + m1[k]; hi[k] = org[k] + m2[k]; } }
		for (int k = 0; k < 3; k++) c[k] = (lo[k] + hi[k]) / 2.0;
		Stuck(c, g); if (g[2] > lo[2] - 64.0) c[2] = g[2] + 1.0;
		TeleportEntity(g_fake, c, NULL_VECTOR, zero);
		PrintToServer("st_goto type=%d data=%d -> %.0f %.0f %.0f", type, data, c[0], c[1], c[2]);
		return Plugin_Handled;
	}
	PrintToServer("st_goto: no such zone");
	return Plugin_Handled;
}
public Action Cmd_Result(int args)
{
	PrintToServer("st_result timer=%d time=%.3f stage=%d practice=%d map_wr=%.3f checkpoints=%d", Shavit_GetTimerStatus(g_fake), Shavit_GetClientTime(g_fake), Shavit_GetClientLastStage(g_fake), Shavit_IsPracticeMode(g_fake), Shavit_GetWorldRecord(0, 0), Shavit_GetTotalCheckpoints(g_fake));
	for (int s = 1; s <= Shavit_GetStageCount(0); s++)
		PrintToServer("  stage %d: wr=%.3f replay=%d", s, Shavit_GetStageWorldRecord(0, s), Shavit_IsReplayDataLoaded(0, 0, s));
	PrintToServer("  map replay=%d", Shavit_IsReplayDataLoaded(0, 0, 0));
	return Plugin_Handled;
}

public Action Cmd_Point(int args)
{
	float p[3], g[3]; p[0] = GetCmdArgFloat(1); p[1] = GetCmdArgFloat(2); p[2] = GetCmdArgFloat(3);
	bool st = Stuck(p, g);
	PrintToServer("st_point %.0f %.0f %.0f stuck=%d lands z=%.0f drop=%.0f", p[0], p[1], p[2], st, g[2], p[2] - g[2]);
	return Plugin_Handled;
}

// step out of the zone the player stands in: straight up, above its top
public Action Cmd_Leave(int args)
{
	float o[3]; GetClientAbsOrigin(g_fake, o); o[2] += GetCmdArgFloat(1);
	float g[3]; float vel[3];
	TeleportEntity(g_fake, o, NULL_VECTOR, vel);
	PrintToServer("st_leave -> z=%.0f stuck=%d", o[2], Stuck(o, g));
	return Plugin_Handled;
}

public Action Cmd_Downloads(int args)
{
	int t = FindStringTable("downloadables"); char f[PLATFORM_MAX_PATH];
	for (int i = 0; i < GetStringTableNumStrings(t); i++) { ReadStringTable(t, i, f, sizeof(f)); PrintToServer("DL %s", f); }
	return Plugin_Handled;
}

// What SourceMod itself would grant to this Steam ID: st_admin STEAM_0:1:23
public Action Cmd_Admin(int args)
{
	char id[64]; GetCmdArgString(id, sizeof(id)); StripQuotes(id);
	AdminId admin = FindAdminByIdentity(AUTHMETHOD_STEAM, id);
	PrintToServer("st_admin %s known=%d root=%d immunity=%d", id, admin != INVALID_ADMIN_ID, admin != INVALID_ADMIN_ID && GetAdminFlag(admin, Admin_Root), admin == INVALID_ADMIN_ID ? 0 : GetAdminImmunityLevel(admin));
	return Plugin_Handled;
}
