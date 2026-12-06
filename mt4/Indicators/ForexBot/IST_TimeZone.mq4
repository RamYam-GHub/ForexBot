//+------------------------------------------------------------------+
//|                                                 IST_TimeZone.mq5 |
//|                                                        Forex Bot |
//|  Shows India Standard Time (IST = UTC+05:30) on any MT5 chart:   |
//|   - live clock panel: IST, broker server time and UTC            |
//|   - IST time labels along the bottom of the chart                |
//|   - IST time of the candle under the mouse                       |
//|   - IST midnight day separators                                  |
//|   - IST session markers + range / entry-window boxes             |
//|     (default 05:30, 12:30, 17:30 IST = the session_fib_breakout  |
//|      strategy of the Forex Bot app)                              |
//|  Broker server time -> UTC: Vantage MT5 servers run on New York  |
//|  time + 7 h (UTC+2 in winter, UTC+3 during US daylight saving),  |
//|  which the default "NY+7" mode follows for every historical bar. |
//+------------------------------------------------------------------+
#property copyright   "Forex Bot"
#property version     "1.21"
#property description "India Standard Time (IST, UTC+5:30) on the chart: live clock, IST time axis, IST time under the mouse, IST day separators and IST session boxes."
#property indicator_chart_window
#ifdef __MQL5__
#property indicator_plots 0
#else
#property strict
#property indicator_buffers 0
#endif

//--- server clock modes
enum ENUM_SERVER_TZ
  {
   TZ_NY7     = 0,   // NY+7 (Vantage, ICMarkets, ...; DST-aware)
   TZ_CURRENT = 1,   // Current server offset (from the live clock)
   TZ_MANUAL  = 2    // Manual offset (hours)
  };
enum ENUM_PANEL_CORNER
  {
   PANEL_RIGHT_TOP    = 0, // Top right
   PANEL_LEFT_TOP     = 1, // Top left
   PANEL_RIGHT_BOTTOM = 2, // Bottom right
   PANEL_LEFT_BOTTOM  = 3  // Bottom left
  };

#ifdef __MQL5__
input group "Broker server time"
#endif
input ENUM_SERVER_TZ    InpServerTZ      = TZ_NY7;          // Server clock
input double            InpManualOffset  = 2.0;             // Manual server offset from UTC (hours)

#ifdef __MQL5__
input group "Clock panel"
#endif
input bool              InpShowPanel     = true;            // Show IST clock panel
input bool              InpPanelDetails  = false;           // Also show date, server time, UTC, PC time and session status
input ENUM_PANEL_CORNER InpCorner        = PANEL_RIGHT_TOP; // Panel position
input int               InpPanelX        = 12;              // Panel margin X (px)
input int               InpPanelY        = 24;              // Panel margin Y (px)
input int               InpFontSize      = 10;              // Font size
input color             InpPanelBg       = C'246,248,250';  // Panel background
input color             InpPanelBorder   = C'208,215,222';  // Panel border
input color             InpPanelText     = C'31,35,40';     // Panel text
input color             InpAccent        = C'9,105,218';    // Accent (IST time)
input color             InpTimeColor     = clrWhite;        // Time colour (time-only panel)

#ifdef __MQL5__
input group "IST time axis"
#endif
input bool              InpAxisLabels    = true;            // IST labels along the bottom
input color             InpAxisColor     = C'9,105,218';    // Axis label colour
input int               InpAxisSpacing   = 90;              // Min. pixels between labels

#ifdef __MQL5__
input group "Mouse"
#endif
input bool              InpMouseTime     = true;            // Show IST time of the candle under the mouse

#ifdef __MQL5__
input group "IST day separators"
#endif
input bool              InpDaySeparators = true;            // Vertical line at IST midnight
input color             InpDayColor      = C'175,184,193';  // Separator colour

#ifdef __MQL5__
input group "IST sessions"
#endif
input bool              InpSessions      = true;            // Mark sessions
input string            InpSessionTimes  = "05:30,12:30,17:30"; // Session start times (IST, comma-separated)
input int               InpRangeMinutes  = 60;              // Range length (minutes)
input int               InpEntryMinutes  = 60;              // Entry window after the range (minutes)
input bool              InpRangeBoxes    = true;            // Draw range / entry boxes (M1-H1)
input color             InpRangeColor    = C'221,244,255';  // Range box colour
input color             InpEntryColor    = C'255,248,197';  // Entry window colour
input color             InpSessionLine   = C'130,80,223';   // Session line colour
input int               InpDays          = 10;              // Days to mark

//--- constants / globals
#define PFX       "ISTTZ_"
const int IST_OFFSET = 19800;            // +05:30
int       g_sessions[];                  // session starts, minutes after IST midnight
datetime  g_lastBar = 0;
string    DAYS[7]  = {"Sun","Mon","Tue","Wed","Thu","Fri","Sat"};
string    MONS[12] = {"Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"};

//+------------------------------------------------------------------+
//| Time zone maths                                                  |
//+------------------------------------------------------------------+
datetime NthSunday(const int year,const int month,const int n)
  {
   MqlDateTime d;
   ZeroMemory(d);
   d.year=year; d.mon=month; d.day=1;
   datetime first=StructToTime(d);
   MqlDateTime f;
   TimeToStruct(first,f);
   int toSunday=(7-f.day_of_week)%7;
   return first+(datetime)((toSunday+7*(n-1))*86400);
  }

//--- server offset from UTC (seconds) for a server-clock time
int ServerOffset(const datetime server_time)
  {
   if(InpServerTZ==TZ_MANUAL)
      return (int)MathRound(InpManualOffset*3600.0);
   if(InpServerTZ==TZ_CURRENT)
      return CurrentOffset();
   //--- NY+7: server = New York local time + 7 h. US DST: 2nd Sunday of March 02:00 -> 1st Sunday of November 02:00
   datetime ny=server_time-7*3600;
   MqlDateTime t;
   TimeToStruct(ny,t);
   datetime dstStart=NthSunday(t.year,3,2)+2*3600;
   datetime dstEnd  =NthSunday(t.year,11,1)+2*3600;
   return (ny>=dstStart && ny<dstEnd) ? 3*3600 : 2*3600;
  }

//--- broker server clock "now" (MT4 has no TimeTradeServer)
int CurrentOffset()
  {
#ifdef __MQL5__
   return (int)MathRound((double)(TimeTradeServer()-TimeGMT())/1800.0)*1800;
#else
   return (int)MathRound((double)(TimeCurrent()-TimeGMT())/1800.0)*1800;
#endif
  }
datetime UTCToServer(const datetime utc)
  {
   datetime s=utc+ServerOffset(utc+3*3600);
   return utc+ServerOffset(s);       // refine once (DST edge)
  }
datetime ServerNow()
  {
#ifdef __MQL5__
   return TimeTradeServer();
#else
   return UTCToServer(TimeGMT());    // ticks between quotes / weekends stay accurate
#endif
  }

datetime ServerToUTC(const datetime s) { return s-ServerOffset(s); }
datetime ServerToIST(const datetime s) { return ServerToUTC(s)+IST_OFFSET; }
datetime ISTToServer(const datetime ist)
  {
   return UTCToServer(ist-IST_OFFSET);
  }

//+------------------------------------------------------------------+
//| Formatting                                                       |
//+------------------------------------------------------------------+
string HMS(const datetime t) { MqlDateTime d; TimeToStruct(t,d); return StringFormat("%02d:%02d:%02d",d.hour,d.min,d.sec); }
string HM(const datetime t)  { MqlDateTime d; TimeToStruct(t,d); return StringFormat("%02d:%02d",d.hour,d.min); }
string DayDate(const datetime t)
  {
   MqlDateTime d;
   TimeToStruct(t,d);
   return StringFormat("%s, %02d %s %d",DAYS[d.day_of_week],d.day,MONS[d.mon-1],d.year);
  }
string ShortDate(const datetime t) { MqlDateTime d; TimeToStruct(t,d); return StringFormat("%s %02d %s",DAYS[d.day_of_week],d.day,MONS[d.mon-1]); }
string OffsetText(const int sec)
  {
   int a=sec<0 ? -sec : sec;
   return StringFormat("UTC%s%d:%02d",sec<0?"-":"+",a/3600,(a%3600)/60);
  }
string Duration(const int sec)
  {
   int m=sec/60;
   if(m<60) return StringFormat("%dm",m);
   return StringFormat("%dh %02dm",m/60,m%60);
  }

//+------------------------------------------------------------------+
//| Object helpers                                                   |
//+------------------------------------------------------------------+
void Prep(const string name)
  {
   ObjectSetInteger(0,name,OBJPROP_SELECTABLE,false);
   ObjectSetInteger(0,name,OBJPROP_SELECTED,false);
   ObjectSetInteger(0,name,OBJPROP_HIDDEN,true);
  }

void Label(const string name,const int x,const int y,const string text,const color clr,const int size,
           const bool bold=false,const ENUM_ANCHOR_POINT anchor=ANCHOR_LEFT_UPPER)
  {
   if(ObjectFind(0,name)<0)
     {
      ObjectCreate(0,name,OBJ_LABEL,0,0,0);
      Prep(name);
     }
   ObjectSetInteger(0,name,OBJPROP_CORNER,CORNER_LEFT_UPPER);
   ObjectSetInteger(0,name,OBJPROP_ANCHOR,anchor);
   ObjectSetInteger(0,name,OBJPROP_XDISTANCE,x);
   ObjectSetInteger(0,name,OBJPROP_YDISTANCE,y);
   ObjectSetString(0,name,OBJPROP_TEXT,text);
   ObjectSetString(0,name,OBJPROP_FONT,bold?"Segoe UI Semibold":"Segoe UI");
   ObjectSetInteger(0,name,OBJPROP_FONTSIZE,size);
   ObjectSetInteger(0,name,OBJPROP_COLOR,clr);
   ObjectSetInteger(0,name,OBJPROP_BACK,false);
  }

void Box(const string name,const int x,const int y,const int w,const int h,const color bg,const color border)
  {
   if(ObjectFind(0,name)<0)
     {
      ObjectCreate(0,name,OBJ_RECTANGLE_LABEL,0,0,0);
      Prep(name);
     }
   ObjectSetInteger(0,name,OBJPROP_CORNER,CORNER_LEFT_UPPER);
   ObjectSetInteger(0,name,OBJPROP_XDISTANCE,x);
   ObjectSetInteger(0,name,OBJPROP_YDISTANCE,y);
   ObjectSetInteger(0,name,OBJPROP_XSIZE,w);
   ObjectSetInteger(0,name,OBJPROP_YSIZE,h);
   ObjectSetInteger(0,name,OBJPROP_BGCOLOR,bg);
   ObjectSetInteger(0,name,OBJPROP_BORDER_TYPE,BORDER_FLAT);
   ObjectSetInteger(0,name,OBJPROP_COLOR,border);
   ObjectSetInteger(0,name,OBJPROP_BACK,false);
  }

void Tag(const string name,const int x,const int y,const string text,const color bg,const color fg)
  {
   //--- read-only edit box = label with a background
   if(ObjectFind(0,name)<0)
     {
      ObjectCreate(0,name,OBJ_EDIT,0,0,0);
      Prep(name);
      ObjectSetInteger(0,name,OBJPROP_READONLY,true);
      ObjectSetInteger(0,name,OBJPROP_ALIGN,ALIGN_CENTER);
     }
   int w=(int)(StringLen(text)*InpFontSize*0.72)+14;
   ObjectSetInteger(0,name,OBJPROP_CORNER,CORNER_LEFT_UPPER);
   ObjectSetInteger(0,name,OBJPROP_XDISTANCE,x-w/2>0 ? x-w/2 : 0);
   ObjectSetInteger(0,name,OBJPROP_YDISTANCE,y);
   ObjectSetInteger(0,name,OBJPROP_XSIZE,w);
   ObjectSetInteger(0,name,OBJPROP_YSIZE,InpFontSize*2+4);
   ObjectSetString(0,name,OBJPROP_TEXT,text);
   ObjectSetString(0,name,OBJPROP_FONT,"Segoe UI Semibold");
   ObjectSetInteger(0,name,OBJPROP_FONTSIZE,InpFontSize-1);
   ObjectSetInteger(0,name,OBJPROP_COLOR,fg);
   ObjectSetInteger(0,name,OBJPROP_BGCOLOR,bg);
   ObjectSetInteger(0,name,OBJPROP_BORDER_COLOR,bg);
  }

void VLine(const string name,const datetime t,const color clr,const ENUM_LINE_STYLE style,const string tip)
  {
   if(ObjectFind(0,name)<0)
     {
      ObjectCreate(0,name,OBJ_VLINE,0,t,0);
      Prep(name);
     }
   ObjectSetInteger(0,name,OBJPROP_TIME,0,t);
   ObjectSetInteger(0,name,OBJPROP_COLOR,clr);
   ObjectSetInteger(0,name,OBJPROP_STYLE,style);
   ObjectSetInteger(0,name,OBJPROP_WIDTH,1);
   ObjectSetInteger(0,name,OBJPROP_BACK,true);
#ifdef __MQL5__
   ObjectSetInteger(0,name,OBJPROP_RAY,true);   // show in all sub-windows
#endif
   ObjectSetString(0,name,OBJPROP_TOOLTIP,tip);
  }

void Rect(const string name,const datetime t1,const double p1,const datetime t2,const double p2,const color clr,const string tip)
  {
   if(ObjectFind(0,name)<0)
     {
      ObjectCreate(0,name,OBJ_RECTANGLE,0,t1,p1,t2,p2);
      Prep(name);
     }
   ObjectSetInteger(0,name,OBJPROP_TIME,0,t1);
   ObjectSetDouble(0,name,OBJPROP_PRICE,0,p1);
   ObjectSetInteger(0,name,OBJPROP_TIME,1,t2);
   ObjectSetDouble(0,name,OBJPROP_PRICE,1,p2);
   ObjectSetInteger(0,name,OBJPROP_COLOR,clr);
   ObjectSetInteger(0,name,OBJPROP_FILL,true);
   ObjectSetInteger(0,name,OBJPROP_BACK,true);
   ObjectSetString(0,name,OBJPROP_TOOLTIP,tip);
  }

void TextAt(const string name,const datetime t,const double price,const string text,const color clr,const ENUM_ANCHOR_POINT anchor)
  {
   if(ObjectFind(0,name)<0)
     {
      ObjectCreate(0,name,OBJ_TEXT,0,t,price);
      Prep(name);
     }
   ObjectSetInteger(0,name,OBJPROP_TIME,0,t);
   ObjectSetDouble(0,name,OBJPROP_PRICE,0,price);
   ObjectSetString(0,name,OBJPROP_TEXT,text);
   ObjectSetString(0,name,OBJPROP_FONT,"Segoe UI");
   ObjectSetInteger(0,name,OBJPROP_FONTSIZE,InpFontSize-2);
   ObjectSetInteger(0,name,OBJPROP_COLOR,clr);
   ObjectSetInteger(0,name,OBJPROP_ANCHOR,anchor);
   ObjectSetInteger(0,name,OBJPROP_BACK,false);
  }

//+------------------------------------------------------------------+
//| Sessions                                                         |
//+------------------------------------------------------------------+
void ParseSessions()
  {
   ArrayResize(g_sessions,0);
   string parts[];
   int n=StringSplit(InpSessionTimes,',',parts);
   for(int i=0;i<n;i++)
     {
      string s=parts[i];
      StringTrimLeft(s);
      StringTrimRight(s);
      string hm[];
      if(StringSplit(s,':',hm)!=2)
         continue;
      int h=(int)StringToInteger(hm[0]),m=(int)StringToInteger(hm[1]);
      if(h<0 || h>23 || m<0 || m>59)
         continue;
      int k=ArraySize(g_sessions);
      ArrayResize(g_sessions,k+1);
      g_sessions[k]=h*60+m;
     }
   ArraySort(g_sessions);
  }

//--- status line for the panel: range forming / entry window / next session
string SessionStatus(const datetime istNow)
  {
   int n=ArraySize(g_sessions);
   if(!InpSessions || n==0)
      return "";
   MqlDateTime d;
   TimeToStruct(istNow,d);
   int nowMin=d.hour*60+d.min;
   datetime midnight=istNow-(datetime)(nowMin*60+d.sec);
   for(int k=0;k<n;k++)
     {
      int S=g_sessions[k];
      if(nowMin>=S && nowMin<S+InpRangeMinutes)
         return StringFormat("S%d range forming, levels fixed at %s IST",k+1,HM(midnight+(S+InpRangeMinutes)*60));
      if(nowMin>=S+InpRangeMinutes && nowMin<S+InpRangeMinutes+InpEntryMinutes)
         return StringFormat("S%d entry window until %s IST",k+1,HM(midnight+(S+InpRangeMinutes+InpEntryMinutes)*60));
     }
   for(int k=0;k<n;k++)
      if(g_sessions[k]>nowMin)
         return StringFormat("Next: S%d %s IST in %s",k+1,HM(midnight+g_sessions[k]*60),
                             Duration((int)(midnight+g_sessions[k]*60-istNow)));
   datetime next=midnight+86400+g_sessions[0]*60;
   return StringFormat("Next: S1 %s IST tomorrow, in %s",HM(next),Duration((int)(next-istNow)));
  }

void DrawSessionsAndDays()
  {
   ObjectsDeleteAll(0,PFX+"day");
   ObjectsDeleteAll(0,PFX+"ses");
   if(!InpDaySeparators && !InpSessions)
      return;
   if(PeriodSeconds()>=PeriodSeconds(PERIOD_D1))
      return;                                             // pointless on D1 and above
   datetime istNow=ServerToIST(ServerNow());
   MqlDateTime d;
   TimeToStruct(istNow,d);
   datetime today=istNow-(datetime)(d.hour*3600+d.min*60+d.sec);
   bool boxes=InpRangeBoxes && PeriodSeconds()<=PeriodSeconds(PERIOD_H1);
   for(int day=0;day<InpDays;day++)
     {
      datetime istMid=today-(datetime)(day*86400);
      MqlDateTime md;
      TimeToStruct(istMid,md);
      if(md.day_of_week==0)
         continue;                                        // Sunday: market closed
      if(InpDaySeparators)
         VLine(PFX+"day"+IntegerToString(day),ISTToServer(istMid),InpDayColor,STYLE_DOT,
               "IST midnight: "+DayDate(istMid));
      if(!InpSessions)
         continue;
      for(int k=0;k<ArraySize(g_sessions);k++)
        {
         datetime s0=ISTToServer(istMid+g_sessions[k]*60);
         datetime s1=ISTToServer(istMid+(g_sessions[k]+InpRangeMinutes)*60);
         datetime s2=ISTToServer(istMid+(g_sessions[k]+InpRangeMinutes+InpEntryMinutes)*60);
         string id=IntegerToString(day)+"_"+IntegerToString(k);
         string startTxt=StringFormat("S%d %s IST",k+1,HM(istMid+g_sessions[k]*60));
         if(s0>ServerNow()+86400)
            continue;
         VLine(PFX+"ses_l"+id,s0,InpSessionLine,STYLE_DASHDOT,startTxt+" ("+ShortDate(istMid)+")");
         if(!boxes || s0>ServerNow())
            continue;
         //--- range high / low from the candles inside the range window
         MqlRates r[];
         datetime now=ServerNow();
         datetime rEnd=(s1<now ? s1 : now)-1;
         int got=CopyRates(_Symbol,_Period,s0,rEnd,r);
         if(got<=0)
            continue;
         double hi=r[0].high,lo=r[0].low;
         for(int i=1;i<got;i++)
           {
            hi=MathMax(hi,r[i].high);
            lo=MathMin(lo,r[i].low);
           }
         double pip=(_Digits==3 || _Digits==5) ? _Point*10 : _Point;
         string rng=StringFormat("%s range: H %s  L %s  (%.0f pips)",startTxt,DoubleToString(hi,_Digits),DoubleToString(lo,_Digits),(hi-lo)/pip);
         Rect(PFX+"ses_r"+id,s0,hi,s1,lo,InpRangeColor,rng);
         if(ServerNow()>=s1)
            Rect(PFX+"ses_e"+id,s1,hi,s2,lo,InpEntryColor,StringFormat("S%d entry window %s-%s IST",k+1,
                 HM(istMid+(g_sessions[k]+InpRangeMinutes)*60),HM(istMid+(g_sessions[k]+InpRangeMinutes+InpEntryMinutes)*60)));
         TextAt(PFX+"ses_t"+id,s0,hi,startTxt,InpSessionLine,ANCHOR_LEFT_LOWER);
        }
     }
  }

//+------------------------------------------------------------------+
//| Clock panel                                                      |
//+------------------------------------------------------------------+
void DrawPanel()
  {
   if(!InpShowPanel)
      return;
   datetime server=ServerNow();
   int off=ServerOffset(server);
   datetime utc=server-off;
   datetime ist=utc+IST_OFFSET;
   int fs=InpFontSize,lh=(int)(fs*1.9);
   int cw=(int)ChartGetInteger(0,CHART_WIDTH_IN_PIXELS);
   int ch=(int)ChartGetInteger(0,CHART_HEIGHT_IN_PIXELS,0);
   bool right=(InpCorner==PANEL_RIGHT_TOP || InpCorner==PANEL_RIGHT_BOTTOM);
   bool bottom=(InpCorner==PANEL_RIGHT_BOTTOM || InpCorner==PANEL_LEFT_BOTTOM);
   if(!InpPanelDetails)
     {
      //--- the IST time alone: no background, no caption
      ObjectDelete(0,PFX+"p_bg");
      ObjectDelete(0,PFX+"p_t1");
      int x=right ? cw-InpPanelX : InpPanelX;
      int y=bottom ? ch-InpPanelY : InpPanelY;
      ENUM_ANCHOR_POINT a=right ? (bottom ? ANCHOR_RIGHT_LOWER : ANCHOR_RIGHT_UPPER) : (bottom ? ANCHOR_LEFT_LOWER : ANCHOR_LEFT_UPPER);
      Label(PFX+"p_t2",x,y,HMS(ist),InpTimeColor,(int)(fs*1.6),true,a);
      return;
     }
   string status=SessionStatus(ist);
   int w=(int)(fs*25.5),h=lh*4+(int)(fs*2.6)+(status!="" ? lh : 0);
   int x=right ? cw-InpPanelX-w : InpPanelX;
   int y=bottom ? ch-InpPanelY-h : InpPanelY;
   Box(PFX+"p_bg",x,y,w,h,InpPanelBg,InpPanelBorder);
   int tx=x+10,ty=y+8;
   Label(PFX+"p_t1",tx,ty,"IST",InpPanelText,fs-1,true);
   Label(PFX+"p_t2",tx+(int)(fs*3.4),ty-3,HMS(ist),InpAccent,(int)(fs*1.6),true);
   ty+=(int)(fs*2.6);
   Label(PFX+"p_d",tx,ty,DayDate(ist)+"  -  UTC+5:30",InpPanelText,fs-1);
   ty+=lh;
   Label(PFX+"p_s",tx,ty,StringFormat("Server  %s  %s  (%s)",HMS(server),ShortDate(server),OffsetText(off)),InpPanelText,fs-1);
   ty+=lh;
   Label(PFX+"p_u",tx,ty,StringFormat("UTC       %s  %s",HMS(utc),ShortDate(utc)),InpPanelText,fs-1);
   ty+=lh;
   string local=StringFormat("This PC  %s",HMS(TimeLocal()));
   Label(PFX+"p_l",tx,ty,local,C'101,109,118',fs-2);
   if(status!="")
     {
      ty+=lh;
      Label(PFX+"p_x",tx,ty,status,C'130,80,223',fs-1,true);
     }
   else
      ObjectDelete(0,PFX+"p_x");
  }

//+------------------------------------------------------------------+
//| IST time axis                                                    |
//+------------------------------------------------------------------+
void DrawAxis()
  {
   ObjectsDeleteAll(0,PFX+"ax");
   if(!InpAxisLabels)
      return;
   int first=(int)ChartGetInteger(0,CHART_FIRST_VISIBLE_BAR);
   int visible=(int)ChartGetInteger(0,CHART_VISIBLE_BARS);
   int cw=(int)ChartGetInteger(0,CHART_WIDTH_IN_PIXELS);
   int ch=(int)ChartGetInteger(0,CHART_HEIGHT_IN_PIXELS,0);
   int bars=Bars(_Symbol,_Period);
   if(visible<=0 || cw<=0 || bars<=0)
      return;
   int last=first-visible+1>0 ? first-visible+1 : 0;
   if(first>bars-1) first=bars-1;
   datetime tL=iTime(_Symbol,_Period,first),tR=iTime(_Symbol,_Period,last);
   if(tL<=0 || tR<=0)
      return;
   //--- label step: smallest "nice" IST step giving at least InpAxisSpacing px between labels
   double pxPerMin=((double)cw/visible)/(PeriodSeconds()/60.0);
   int steps[]={1,5,10,15,30,60,120,180,240,360,720,1440,2880,10080,43200};
   int step=steps[ArraySize(steps)-1];
   for(int i=0;i<ArraySize(steps);i++)
      if(steps[i]>=PeriodSeconds()/60 && steps[i]*pxPerMin>=InpAxisSpacing)
        {
         step=steps[i];
         break;
        }
   datetime istL=ServerToIST(tL),istR=ServerToIST(tR)+PeriodSeconds();
   long stepSec=(long)step*60;
   datetime t=(datetime)(((long)istL/stepSec+1)*stepSec);   // first round IST time after the left edge
   if(step>=1440)
      t=(datetime)(((long)istL/86400+1)*86400);
   int count=0,lastX=-1000;
   double pmin=ChartGetDouble(0,CHART_PRICE_MIN,0);
   while(t<=istR && count<60)
     {
      datetime srv=ISTToServer(t);
      int shift=iBarShift(_Symbol,_Period,srv,false);
      datetime bt=iTime(_Symbol,_Period,shift);
      int x,y;
      if(shift>=0 && bt>0 && MathAbs((long)(bt-srv))<(long)stepSec && ChartTimePriceToXY(0,0,bt,pmin,x,y)
         && x>20 && x<cw-60 && x-lastX>=InpAxisSpacing*0.8)
        {
         MqlDateTime d;
         TimeToStruct(t,d);
         bool midnight=(d.hour==0 && d.min==0);
         string txt=(step>=1440 || midnight) ? StringFormat("%02d %s",d.day,MONS[d.mon-1]) : HM(t);
         Label(PFX+"ax"+IntegerToString(count),x,ch-4,txt,InpAxisColor,InpFontSize-2,midnight,ANCHOR_LOWER);
         lastX=x;
        }
      count++;
      t+=(datetime)(step>=1440 ? 86400*(step/1440) : stepSec);
     }
   Label(PFX+"ax_unit",cw-6,ch-4,"IST",InpAxisColor,InpFontSize-2,true,ANCHOR_RIGHT_LOWER);
  }

//+------------------------------------------------------------------+
//| Mouse readout                                                    |
//+------------------------------------------------------------------+
void MouseTime(const int x,const int y)
  {
   if(!InpMouseTime)
      return;
   int sub;
   datetime t;
   double price;
   int ch=(int)ChartGetInteger(0,CHART_HEIGHT_IN_PIXELS,0);
   if(!ChartXYToTimePrice(0,x,y,sub,t,price) || sub!=0 || y>ch || t<=0)
     {
      ObjectDelete(0,PFX+"mouse");
      ChartRedraw();
      return;
     }
   int shift=iBarShift(_Symbol,_Period,t,false);
   datetime bt=shift>=0 ? iTime(_Symbol,_Period,shift) : t;
   datetime ist=ServerToIST(bt);
   Tag(PFX+"mouse",x,ch-InpFontSize*2-26,StringFormat("IST %s  %s",HM(ist),ShortDate(ist)),InpAccent,clrWhite);
   ChartRedraw();
  }

//+------------------------------------------------------------------+
//| Indicator events                                                 |
//+------------------------------------------------------------------+
int OnInit()
  {
   ParseSessions();
   IndicatorSetString(INDICATOR_SHORTNAME,"IST Time Zone");
   if(InpMouseTime)
      ChartSetInteger(0,CHART_EVENT_MOUSE_MOVE,true);
   EventSetTimer(1);
   DrawPanel();
   DrawSessionsAndDays();
   DrawAxis();
   ChartRedraw();
   return(INIT_SUCCEEDED);
  }

void OnDeinit(const int reason)
  {
   EventKillTimer();
   ObjectsDeleteAll(0,PFX);
   ChartRedraw();
  }

int OnCalculate(const int rates_total,const int prev_calculated,const datetime &time[],const double &open[],
                const double &high[],const double &low[],const double &close[],const long &tick_volume[],
                const long &volume[],const int &spread[])
  {
   if(rates_total<=0)
      return(0);
   datetime lastBar=ArrayGetAsSeries(time) ? time[0] : time[rates_total-1];   // MT4 arrays are series
   if(lastBar!=g_lastBar || prev_calculated==0)
     {
      g_lastBar=lastBar;
      DrawSessionsAndDays();             // new candle: range boxes grow, new sessions appear
      DrawAxis();
      ChartRedraw();
     }
   return(rates_total);
  }

void OnTimer()
  {
   DrawPanel();
   static int ticks=0;
   if(++ticks%30==0)                     // refresh sessions every 30 s even without new candles
      DrawSessionsAndDays();
   ChartRedraw();
  }

void OnChartEvent(const int id,const long &lparam,const double &dparam,const string &sparam)
  {
   if(id==CHARTEVENT_CHART_CHANGE)
     {
      DrawPanel();
      DrawAxis();
      ChartRedraw();
     }
   else if(id==CHARTEVENT_MOUSE_MOVE)
      MouseTime((int)lparam,(int)dparam);
  }
//+------------------------------------------------------------------+
