"""A4 trace sheet with an optional detailed view of closely spaced events."""
import os
import math
from pathlib import Path
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics as metrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib import colors

W,H=A4
L,R=37,W-37
INK='#132F43'
MID='#466175'
SOFT='#ECF4F6'
GRID='#CFDDE3'
ACC='#00766E'
MARK='#BC510C'
REG='OTDR-Regular'
BOLD='OTDR-Bold'


def fonts():
    if REG in metrics.getRegisteredFontNames() and BOLD in metrics.getRegisteredFontNames():
        return
    root=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'Fonts'
    for a,b in [('msyh.ttc','msyhbd.ttc'),('Deng.ttf','Dengb.ttf'),('simsun.ttc','simhei.ttf')]:
        if (root/a).exists() and (root/b).exists():
            metrics.registerFont(TTFont(REG,str(root/a),subfontIndex=0))
            metrics.registerFont(TTFont(BOLD,str(root/b),subfontIndex=0))
            return
    raise ValueError('未找到中文字体，请安装微软雅黑或等线。')


def fmt(val, digits=3, unit=''):
    if val is None:
        return '—'
    return (f'{val:g}' if digits is None else f'{val:.{digits}f}') + ((' '+unit) if unit else '')


class Report:
    def __init__(self,temp,files,hide_page_numbers=True,metres=True):
        fonts()
        self.hide_page_numbers=hide_page_numbers
        self.metres=metres
        self.c=canvas.Canvas(str(temp),pagesize=A4,pageCompression=1,pdfVersion=(1,7))
        self.multi=len({s for s,p in files})>1
        self.c.setTitle('OTDR 光纤测试报告  |  '+('多文件夹' if self.multi else files[0][0]))
        self.c.setSubject('SOR 原始采样曲线与事件记录')
        self.c.setAuthor('SOR 批量导出工具')
        self.c.showOutline()
        self.folder=self.group=None
        self.count=len(files)
        self.pages=0

    def mark(self,key,text,depth,closed=False):
        self.c.bookmarkPage(key)
        self.c.addOutlineEntry(text,key,level=depth,closed=closed)

    def txt(self,x,top,value,size=9,clr=INK,bold=False,align='left',maxw=None):
        f=BOLD if bold else REG
        s=str(value) if value is not None and value!='' else '—'
        if maxw and metrics.stringWidth(s,f,size)>maxw:
            size=max(6.5,size*maxw/metrics.stringWidth(s,f,size))
            if metrics.stringWidth(s,f,size)>maxw:
                mid=len(s)//2
                k=1
                while k<mid and metrics.stringWidth(s[:mid-k]+'…'+s[mid+k:],f,size)>maxw:
                    k+=1
                s=s[:mid-k]+'…'+s[mid+k:]
        self.c.setFont(f,size)
        self.c.setFillColor(colors.HexColor(clr))
        {'left':self.c.drawString,'right':self.c.drawRightString,'center':self.c.drawCentredString}[align](x,H-top,s)

    def line(self,x1,y1,x2,y2,color=GRID,w=.6):
        self.c.setLineWidth(w)
        self.c.setStrokeColor(colors.HexColor(color))
        self.c.line(x1,H-y1,x2,H-y2)

    def box(self,x,top,w,h,color):
        self.c.setFillColor(colors.HexColor(color))
        self.c.rect(x,H-top-h,w,h,fill=1,stroke=0)

    def heading(self,data,folder,i,continued=False):
        self.txt(L,39,'OTDR  /  光纤测试报告',11,ACC,True)
        self.txt(R,39,folder,9,MID,align='right',maxw=320)
        self.line(L,49,R,49,ACC,1)
        self.txt(L,75,data['name'],16,INK,True,maxw=R-L)
        time=data['timestamp'] or '时间未记录'
        self.txt(L,94,time+'  (UTC+8)',9,MID)
        info='   /   '.join(str(data.get(k)) for k in ('fiber_type','supplier','model','software') if data.get(k))
        self.txt(R,94,info,9,MID,align='right',maxw=330)
        self.line(L,792,R,792)
        self.txt(L,809,'SOR 原始记录    /    未重新分析曲线',8,MID)
        if not self.hide_page_numbers:
            self.txt(R,809,('续页    /    ' if continued else '')+f'文件 {i} / {self.count}      ·      第 {self.pages+1} 页',8,MID,align='right')

    def distance(self,km,with_unit=False):
        if self.metres:
            return fmt(None if km is None else km*1000,1,'m' if with_unit else '')
        return fmt(km,4,'km' if with_unit else '')

    def summary(self,d):
        self.box(L,109,R-L,55,SOFT)
        derived=d['loss_source']=='sections'
        terms=[('事件跨度' if derived else '链路长度',self.distance(d['length_km'],True)),
               ('总损耗（计算）' if derived else '总损耗',fmt(d['total_loss_db'],3,'dB')),
               ('波长',fmt(d['wavelength_nm'],None,'nm')),
               ('脉宽',fmt(d['pulse_ns'],None,'ns'))]
        for j,(label,value) in enumerate(terms):
            x=L+(R-L)*j/4
            if j:
                self.line(x,119,x,154)
            self.txt(x+13,127,label,8.5,MID)
            self.txt(x+13,150,value,14,INK,True,maxw=112)
        span=fmt(d['range_km']*1000,0,'m') if self.metres else fmt(d['range_km'],2,'km')
        p=[('量程',span),('分辨率',fmt(d['resolution_m'],3,'m')),('持续时间',fmt(d['duration_s'],None,'s')),
           ('折射率',fmt(d['ior'],5)),('背向散射',fmt(d['backscatter_db'],1,'dB')),('跨段光回损',fmt(d['orl_db'],3,'dB')),
           ('接头损耗阈值',fmt(d['loss_threshold_db'],3,'dB')),('反射率阈值',fmt(d['reflection_threshold_db'],1,'dB')),('末端阈值',fmt(d['end_threshold_db'],1,'dB'))]
        for j,(k,v) in enumerate(p):
            x=L+j%3*180
            y=185+j//3*19
            self.txt(x,y,k,8.6,MID)
            self.txt(x+155,y,v,9,INK,align='right',maxw=90)
        self.line(L,236,R,236)

    def chart(self,d,top,height,extent=None):
        values=d['db']
        left=L+30
        right=R-12
        bottom=top+height
        y0=top+23
        start=1000*d['start_km']
        interval=d['resolution_m']
        length=extent or max(1,1000*d['range_km'])
        if not extent and abs(length-interval*(len(values)-1))>0.005*length:
            length=max(length, interval*(len(values)-1))
        self.txt(L,top,'起点附近放大' if extent else '全程曲线',10.5,INK,True)
        self.txt(R,top,'相对电平 (dB)     /     距离 (m)',8.5,MID,align='right')
        scale=max(5,math.ceil(max(values)/5)*5)
        ystep=10 if scale>40 else 5
        if height<140:
            ystep=10
        def ty(v):
            return bottom-v*(bottom-y0)/scale
        def tx(m):
            return left+(m-start)*(right-left)/length
        for val in range(0,scale+1,ystep):
            yy=ty(val)
            self.line(left,yy,right,yy,GRID,.45)
            self.txt(left-7,yy+2.5,val,7.6,MID,align='right')
        for j in range(11):
            x=left+j*(right-left)/10
            self.line(x,y0,x,bottom,GRID,.45)
            self.txt(x,bottom+14,f'{start+length*j/10:.5g}',7.6,MID,align='center',maxw=42)
        self.c.saveState()
        clip=self.c.beginPath()
        clip.rect(left-0.3,H-bottom-0.3,right-left+.6,bottom-y0+.6)
        self.c.clipPath(clip,stroke=0)
        path=self.c.beginPath()
        path.moveTo(left,H-ty(values[0]))
        step=interval*(right-left)/length
        end=min(len(values),2+int(length/interval))
        for ix in range(1,end):
            path.lineTo(round(left+ix*step,2),round(H-ty(values[ix]),2))
        self.c.setLineWidth(.85 if extent else .43)
        self.c.setStrokeColor(colors.HexColor(ACC))
        self.c.setLineJoin(1)
        self.c.drawPath(path)
        self.c.restoreState()
        last=-100
        for event in d['events']:
            x=tx(event['km']*1000)
            if left-.1 <= x <= right+.1:
                self.line(x,y0-2,x,y0+6,MARK,1.5)
                if x-last>=16:
                    self.txt(x,y0-5,event['number'],7.3,MARK,True,'center')
                    last=x

    def table(self,events,top,continued=False):
        self.txt(L,top,'事件列表'+('（续）' if continued else ''),10.5,INK,True)
        unit='m' if self.metres else 'km'
        self.txt(R,top,f'距离以 {unit} 计，损耗和反射率以 dB 计',8.4,MID,align='right')
        suffix=' (m)' if self.metres else ''
        cols=[('序号',26),('类型',76),('位置'+suffix,138),('损耗',196),('反射率',252),('区段长度'+suffix,316),('区段损耗',380),('衰减 (dB/km)',456),('累计损耗',516)]
        self.box(L,top+9,R-L,20,SOFT)
        for label,x in cols:
            self.txt(L+x,top+22.5,label,8.1,MID,True,'right')
        for j,e in enumerate(events):
            y=top+42+17*j
            fields=[e['number'],e['type'],self.distance(e['km']),fmt(e['loss_db']),fmt(e['reflectance_db']),
                    self.distance(e['section_km']),fmt(e['section_loss_db']),fmt(e['slope_db_km']),fmt(e['cumulative_db'])]
            prev=0
            for (_,x),value in zip(cols,fields):
                self.txt(L+x,y,value,8.4,INK,align='right',maxw=x-prev-3)
                prev=x
            self.line(L,y+5,R,y+5,GRID,.4)
        if not events:
            self.txt(L,top+48,'文件中未记录事件。',9,MARK)

    def add(self,d,path,folder,group,i):
        if self.folder!=folder:
            if self.multi:
                self.mark(f'd{i}',folder,0,True)
            self.folder=folder
            self.group=None
        if self.group!=group:
            self.mark(f'g{i}', group,int(self.multi),True)
            self.group=group
        self.mark(f'f{i}',path.stem,int(self.multi)+1)
        self.heading(d,folder,i)
        self.summary(d)
        ev=d['events']
        span=d['range_km']*1000
        far=(ev[-1]['km']-d['start_km'])*1000 if ev else 0
        zoom=0<far<span*.2 and len(ev)<=6 and far>0
        if zoom:
            self.chart(d,260,145)
            step=10**max(0,math.floor(math.log10(far)))
            size=math.ceil(far*1.32/step)*step
            self.chart(d,450,116,max(10,size))
            top=610
        else:
            self.chart(d,260,169 if len(ev)>8 else 227)
            top=472 if len(ev)>8 else 531
        rows=int((754-top-30)//17)
        self.table(ev[:rows],top)
        if len(ev)<2:
            text='原文件只记录了起点，无法据此确认链路长度和总损耗。' if len(ev)==1 and far==0 else '原文件未记录足够的事件，无法据此确认完整链路。'
            self.txt(L,top+89,text,9,MARK,True)
            self.txt(L,top+109,'如需重新识别事件，请在 OTDR 曲线工具箱中打开原文件并复核。',8.7,MID)
        elif d['loss_source']=='sections':
            self.txt(L,766,'总损耗由区段损耗和中间事件损耗相加得出，不计两端事件损耗。',8,MID)
        self.txt(L,780,'曲线以最低采样点为 0 dB。橙色标记表示原文件中的事件位置。横线表示无数据。',8,MID)
        self.c.showPage()
        self.pages+=1
        for idx in range(rows,len(ev),34):
            self.heading(d,folder,i,True)
            self.table(ev[idx:idx+34],131,True)
            self.c.showPage()
            self.pages+=1

    def finish(self):
        self.c.save()
        return self.pages
