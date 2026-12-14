/*
 * surf_private - glue for a private, no-time-limit surf server.
 *
 *  - rounds and maps never end on their own
 *  - !srep / !brep / !wrep jump straight into spectating a record
 *  - remembers the current map so a restart or crash comes back to it
 *  - "surf_status" feeds the web panel
 *
 * License: GPLv3 (links against shavit's timer, which is GPLv3)
 */
#include <sourcemod>
#include <sdktools>
#include <cstrike>

#undef REQUIRE_PLUGIN
#include <shavit/core>
#include <shavit/zones>
#include <shavit/wr>
#include <shavit/rankings>
#include <shavit/replay-playback>

#pragma semicolon 1
#pragma newdecls required

#define VERSION "1.0.0"
#define LASTMAP_FILE "data/surf_lastmap.txt"

public Plugin myinfo =
{
	name = "Surf Private",
	author = "css-surf",
	description = "Endless maps, direct record replays and panel status",
	version = VERSION,
	url = ""
};

public APLRes AskPluginLoad2(Handle myself, bool late, char[] error, int err_max)
{
	// The plugin must still load (and keep rounds endless) if a timer module is missing.
	MarkNativeAsOptional("Shavit_GetStageCount");
	MarkNativeAsOptional("Shavit_ZoneExists");
	MarkNativeAsOptional("Shavit_GetMapTracks");
	MarkNativeAsOptional("Shavit_GetMapTier");
	MarkNativeAsOptional("Shavit_GetTimerStatus");
	MarkNativeAsOptional("Shavit_GetClientTime");
	MarkNativeAsOptional("Shavit_GetClientTrack");
	MarkNativeAsOptional("Shavit_GetClientLastStage");
	MarkNativeAsOptional("Shavit_GetBhopStyle");
	MarkNativeAsOptional("Shavit_IsPracticeMode");
	MarkNativeAsOptional("Shavit_StartReplay");
	MarkNativeAsOptional("Shavit_IsReplayDataLoaded");
	MarkNativeAsOptional("Shavit_IsReplayEntity");
	MarkNativeAsOptional("Shavit_GetReplayBotIndex");
	MarkNativeAsOptional("Shavit_GetReplayStatus");
	MarkNativeAsOptional("Shavit_GetReplayStarter");
	MarkNativeAsOptional("Shavit_GetReplayName");
	MarkNativeAsOptional("Shavit_GetReplayLength");
	MarkNativeAsOptional("Shavit_PrintToChat");
	return APLRes_Success;
}

public void OnPluginStart()
{
	RegConsoleCmd("sm_srep", Command_StageReplay, "Spectate the record of a stage. Usage: !srep [stage]");
	RegConsoleCmd("sm_stagereplay", Command_StageReplay, "Spectate the record of a stage. Usage: !stagereplay [stage]");
	RegConsoleCmd("sm_wrcpreplay", Command_StageReplay, "Spectate the record of a stage. Usage: !wrcpreplay [stage]");
	RegConsoleCmd("sm_brep", Command_BonusReplay, "Spectate the record of a bonus. Usage: !brep [bonus]");
	RegConsoleCmd("sm_bonusreplay", Command_BonusReplay, "Spectate the record of a bonus. Usage: !bonusreplay [bonus]");
	RegConsoleCmd("sm_wrep", Command_MapReplay, "Spectate the map record.");
	RegConsoleCmd("sm_wrreplay", Command_MapReplay, "Spectate the map record.");
	RegServerCmd("surf_status", Command_Status, "Machine readable status for the web panel.");
}

// ---------------------------------------------------------------- endless maps

int g_mapStart;

public void OnMapStart()
{
	g_mapStart = GetTime();
	char map[PLATFORM_MAX_PATH], path[PLATFORM_MAX_PATH];
	GetCurrentMap(map, sizeof(map));
	BuildPath(Path_SM, path, sizeof(path), LASTMAP_FILE);
	File f = OpenFile(path, "w");
	if (f != null)
	{
		f.WriteLine("%s", map);
		delete f;
	}
}

public void OnConfigsExecuted()
{
	// Every plugin writes its own cfg/sourcemod/plugin.*.cfg with defaults; running ours
	// last means they can never undo these settings. custom.cfg is the user's own file.
	ServerCommand("exec surf/overrides.cfg");
	ServerCommand("exec surf/custom.cfg");
	CreateTimer(1.0, Timer_EnforceEndless, _, TIMER_FLAG_NO_MAPCHANGE);
}

public Action Timer_EnforceEndless(Handle timer)
{
	SetCvar("mp_timelimit", "0");
	SetCvar("mp_maxrounds", "0");
	SetCvar("mp_winlimit", "0");
	SetCvar("mp_fraglimit", "0");
	SetCvar("mp_ignore_round_win_conditions", "1");
	return Plugin_Stop;
}

void SetCvar(const char[] name, const char[] value)
{
	ConVar cvar = FindConVar(name);
	if (cvar == null)
		return;
	char current[32];
	cvar.GetString(current, sizeof(current));
	if (!StrEqual(current, value))
		cvar.SetString(value);
}

// A round ending would respawn everybody in the middle of their run.
public Action CS_OnTerminateRound(float &delay, CSRoundEndReason &reason)
{
	return Plugin_Handled;
}

// -------------------------------------------------------------- record replays

bool Available(const char[] fn)
{
	return GetFeatureStatus(FeatureType_Native, fn) == FeatureStatus_Available;
}

public Action Command_StageReplay(int client, int args)
{
	if (!Ready(client))
		return Plugin_Handled;

	int stages = Shavit_GetStageCount(Track_Main);
	if (stages < 2)
	{
		Shavit_PrintToChat(client, "This map has no stages. Use !wrep to watch the map record.");
		return Plugin_Handled;
	}

	int stage;
	if (args > 0)
		stage = GetCmdArgInt(1);
	else
		stage = IsPlayerAlive(client) ? Shavit_GetClientLastStage(client) : 1;

	if (stage < 1 || stage > stages)
	{
		Shavit_PrintToChat(client, "Pick a stage from 1 to %d, for example !srep 2", stages);
		return Plugin_Handled;
	}

	char what[32];
	FormatEx(what, sizeof(what), "stage %d", stage);
	Watch(client, Track_Main, stage, what);
	return Plugin_Handled;
}

public Action Command_BonusReplay(int client, int args)
{
	if (!Ready(client))
		return Plugin_Handled;

	int bonus = (args > 0) ? GetCmdArgInt(1) : 1;
	if (bonus < 1 || bonus >= TRACKS_SIZE || !Shavit_ZoneExists(Zone_Start, bonus))
	{
		Shavit_PrintToChat(client, "This map has no bonus %d.", bonus);
		return Plugin_Handled;
	}

	char what[32];
	FormatEx(what, sizeof(what), "bonus %d", bonus);
	Watch(client, bonus, 0, what);
	return Plugin_Handled;
}

public Action Command_MapReplay(int client, int args)
{
	if (Ready(client))
		Watch(client, Track_Main, 0, "map");
	return Plugin_Handled;
}

bool Ready(int client)
{
	if (client < 1 || !IsClientInGame(client))
		return false;

	if (!Available("Shavit_StartReplay") || !Available("Shavit_GetStageCount"))
	{
		ReplyToCommand(client, "[Surf] Replays are not available right now.");
		return false;
	}
	return true;
}

void Watch(int client, int track, int stage, const char[] what)
{
	int style = 0;
	if (!Shavit_IsReplayDataLoaded(style, track, stage))
	{
		Shavit_PrintToChat(client, "No %s record has been set yet.", what);
		return;
	}

	int bot = -1;
	int type = Replay_Dynamic;
	int mine = FindReplayStartedBy(client);

	if (mine > 0)
	{
		// The timer refuses a second replay per player. Restarting the one they already
		// have without an owner first releases it, so !srep 3 then !srep 4 just works.
		bot = Shavit_StartReplay(style, track, stage, -1.0, 0, mine, Replay_Dynamic, false);
		if (bot < 1)
			bot = mine;
	}
	else
	{
		int central = Shavit_GetReplayBotIndex(-1, -1);
		if (central > 0 && Shavit_GetReplayStatus(central) == Replay_Idle)
		{
			bot = central;
			type = Replay_Central;
		}
	}

	if (Shavit_StartReplay(style, track, stage, -1.0, client, bot, type, false) < 1)
	{
		Shavit_PrintToChat(client, "All replay bots are busy. Try again in a moment.");
		return;
	}

	char name[MAX_NAME_LENGTH];
	Shavit_GetReplayName(style, track, stage, name, sizeof(name));
	float time = Shavit_GetReplayLength(style, track, stage);
	char clock[32];
	FormatSeconds(time, clock, sizeof(clock), true);
	Shavit_PrintToChat(client, "Watching the %s record: %s by %s", what, clock, name);
}

int FindReplayStartedBy(int client)
{
	for (int i = 1; i <= MaxClients; i++)
	{
		if (IsClientInGame(i) && IsFakeClient(i) && Shavit_IsReplayEntity(i) && Shavit_GetReplayStarter(i) == client)
			return i;
	}
	return 0;
}

// --------------------------------------------------------------- panel status

public Action Command_Status(int args)
{
	char map[PLATFORM_MAX_PATH], esc[PLATFORM_MAX_PATH * 2];
	GetCurrentMap(map, sizeof(map));
	Escape(map, esc, sizeof(esc));

	bool zones = Available("Shavit_ZoneExists");
	int bonuses = 0;
	if (zones)
	{
		for (int t = 1; t < TRACKS_SIZE; t++)
			if (Shavit_ZoneExists(Zone_Start, t) && Shavit_ZoneExists(Zone_End, t))
				bonuses++;
	}

	char broken[512];
	FindBroken(broken, sizeof(broken));

	ConVar limit = FindConVar("mp_timelimit");
	PrintToServer("{\"t\":\"map\",\"map\":\"%s\",\"uptime\":%d,\"timelimit\":%d,\"timer\":%s,\"start\":%s,\"end\":%s,\"stages\":%d,\"bonuses\":%d,\"tier\":%d,\"broken\":\"%s\"}",
		esc, GetTime() - g_mapStart, limit == null ? -1 : limit.IntValue,
		JBool(Available("Shavit_GetClientTime")),
		JBool(zones && Shavit_ZoneExists(Zone_Start, Track_Main)),
		JBool(zones && Shavit_ZoneExists(Zone_End, Track_Main)),
		Available("Shavit_GetStageCount") ? Shavit_GetStageCount(Track_Main) : 0,
		bonuses,
		Available("Shavit_GetMapTier") ? Shavit_GetMapTier() : 0,
		broken);

	for (int i = 1; i <= MaxClients; i++)
	{
		if (!IsClientConnected(i))
			continue;

		char name[MAX_NAME_LENGTH], ename[MAX_NAME_LENGTH * 2 + 2], auth[32];
		GetClientName(i, name, sizeof(name));
		Escape(name, ename, sizeof(ename));
		bool bot = IsFakeClient(i);
		bool ingame = IsClientInGame(i);
		if (bot || !GetClientAuthId(i, AuthId_Steam2, auth, sizeof(auth)))
			strcopy(auth, sizeof(auth), "");

		bool timer = ingame && !bot && Available("Shavit_GetTimerStatus");
		int status = timer ? view_as<int>(Shavit_GetTimerStatus(i)) : 0;
		PrintToServer("{\"t\":\"player\",\"userid\":%d,\"name\":\"%s\",\"steamid\":\"%s\",\"bot\":%s,\"ingame\":%s,\"team\":%d,\"ping\":%d,\"connected\":%d,\"running\":%s,\"time\":%.3f,\"track\":%d,\"stage\":%d,\"practice\":%s,\"admin\":%s}",
			GetClientUserId(i), ename, auth, JBool(bot), JBool(ingame),
			ingame ? GetClientTeam(i) : 0,
			(ingame && !bot) ? RoundToNearest(GetClientAvgLatency(i, NetFlow_Outgoing) * 1000.0) : 0,
			bot ? 0 : RoundToFloor(GetClientTime(i)),
			JBool(status == 1),
			timer ? Shavit_GetClientTime(i) : 0.0,
			timer ? Shavit_GetClientTrack(i) : 0,
			timer ? Shavit_GetClientLastStage(i) : 0,
			JBool(timer && Shavit_IsPracticeMode(i)),
			JBool(!bot && GetUserAdmin(i) != INVALID_ADMIN_ID));
	}

	PrintToServer("{\"t\":\"end\"}");
	return Plugin_Handled;
}

// Plugins that stopped and extensions that did not load, as a comma separated list.
void FindBroken(char[] out, int size)
{
	out[0] = '\0';
	Handle it = GetPluginIterator();
	while (MorePlugins(it))
	{
		Handle plugin = ReadPlugin(it);
		PluginStatus status = GetPluginStatus(plugin);
		if (status == Plugin_Running || status == Plugin_Paused || status == Plugin_Loaded)
			continue;
		char file[PLATFORM_MAX_PATH];
		GetPluginFilename(plugin, file, sizeof(file));
		Append(out, size, file);
	}
	delete it;

	static const char needed[][] = {"sdktools.ext", "sdkhooks.ext", "dhooks.ext", "clientprefs.ext", "closestpos.ext", "dbi.sqlite.ext", "game.cstrike.ext"};
	char error[128];
	for (int i = 0; i < sizeof(needed); i++)
	{
		// -2 = not asked for yet, 1 = fine
		int status = GetExtensionFileStatus(needed[i], error, sizeof(error));
		if (status == 0 || status == -1)
			Append(out, size, needed[i]);
	}
}

void Append(char[] out, int size, const char[] item)
{
	char clean[PLATFORM_MAX_PATH * 2];
	Escape(item, clean, sizeof(clean));
	if (strlen(out) + strlen(clean) + 3 < size)
		Format(out, size, "%s%s%s", out, out[0] == '\0' ? "" : ", ", clean);
}

char[] JBool(bool value)
{
	char s[6];
	strcopy(s, sizeof(s), value ? "true" : "false");
	return s;
}

void Escape(const char[] input, char[] output, int size)
{
	int o = 0;
	for (int i = 0; input[i] != '\0' && o < size - 2; i++)
	{
		int c = input[i] & 0xFF;
		if (c < 0x20)
			continue;
		if (c == '"' || c == '\\')
			output[o++] = '\\';
		output[o++] = input[i];
	}
	output[o] = '\0';
}
