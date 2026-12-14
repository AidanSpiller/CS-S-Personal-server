// TEST ONLY. Makes the timer treat a bot named "SelfTest*" as a human with a Steam account,
// so the real record/replay/saveloc code paths run without a game client.
#if defined _testhuman_included
 #endinput
#endif
#define _testhuman_included
stock bool TH_IsFake(int c)
{
	if (!IsFakeClient(c)) return false;
	char n[MAX_NAME_LENGTH]; GetClientName(c, n, sizeof(n));
	return StrContains(n, "SelfTest") != 0;
}
stock int TH_Account(int c, bool validate = true)
{
	if (IsFakeClient(c) && !TH_IsFake(c)) return 4242;
	return GetSteamAccountID(c, validate);
}
stock bool TH_AuthId(int c, AuthIdType t, char[] b, int l, bool validate = true)
{
	if (IsFakeClient(c) && !TH_IsFake(c)) { strcopy(b, l, t == AuthId_Steam3 ? "[U:1:4242]" : "STEAM_0:0:2121"); return true; }
	return GetClientAuthId(c, t, b, l, validate);
}
stock float TH_Time(int c) { return IsFakeClient(c) ? 60.0 : GetClientTime(c); }
stock float TH_Latency(int c, NetFlow f) { return IsFakeClient(c) ? 0.02 : GetClientAvgLatency(c, f); }
#define GetClientTime TH_Time
#define GetClientAvgLatency TH_Latency
#define IsFakeClient TH_IsFake
#define GetSteamAccountID TH_Account
#define GetClientAuthId TH_AuthId
