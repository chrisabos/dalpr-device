"""Draws the rev A UPS schematic as two PNG sheets (schemdraw). Usage: python3 schematic.py <out_dir>
This is a readable drawing of the circuit in README.md, not a KiCad file: no ERC, no footprints."""
import schemdraw, schemdraw.elements as elm
schemdraw.config(fontsize=11, lw=1.1)
import sys, os
OUT=(sys.argv[1] if len(sys.argv)>1 else '.').rstrip('/')+'/'

def ic(d, at, name, part, left, right, w=4.2, pinsp=0.75):
    pins=[elm.IcPin(name=n, pin=str(p), side='L', anchorname=f'L{i}') for i,(n,p,_) in enumerate(left)]
    pins+=[elm.IcPin(name=n, pin=str(p), side='R', anchorname=f'R{i}') for i,(n,p,_) in enumerate(right)]
    h=max(len(left),len(right))*pinsp+0.8
    I=d.add(elm.Ic(pins=pins, size=(w,h), pinspacing=pinsp, edgepadW=0.6, edgepadH=0.5, label=f'{name}  {part}'.replace('\n','  '), lblsize=11, lblloc='top', lblofst=0.3).right().at(at).anchor('center'))
    for i,(n,p,net) in enumerate(left):
        if net: lab(d, getattr(I, f'L{i}'), 'left', net)
    for i,(n,p,net) in enumerate(right):
        if net: lab(d, getattr(I, f'R{i}'), 'right', net)
    return I

def lab(d, pt, side, net, L=1.2):
    if net=='GND':
        if side=='left': d.add(elm.Line().at(pt).left(L/2)); d.add(elm.Ground().anchor('start'))
        else: d.add(elm.Line().at(pt).right(L/2)); d.add(elm.Ground().anchor('start'))
        return
    ln=d.add(elm.Line().at(pt).left(L) if side=='left' else elm.Line().at(pt).right(L))
    d.add(elm.Label().at(ln.end).label(net, loc='left' if side=='left' else 'right', fontsize=11, color='#1a4f8a'))

def chain(d, at, top, parts, bottom='GND'):
    """vertical: net label top, parts (list of (kind,label)), bottom net or GND; mid nets via ('tap',name)"""
    d.add(elm.Dot(open=False).at(at)); d.add(elm.Label().at(at).label(top, loc='top', fontsize=11, color='#1a4f8a'))
    cur=at
    for k,lb in parts:
        if k=='tap':
            d.add(elm.Dot().at(cur))
            t=d.add(elm.Line().at(cur).right(0.6)); d.add(elm.Label().at(t.end).label(lb, loc='right', fontsize=11, color='#1a4f8a'))
            continue
        E={'R':elm.Resistor,'C':elm.Capacitor,'CP':elm.Capacitor2,'D':elm.Diode,'Z':elm.Zener,'L':elm.Inductor2}[k]
        e=d.add(E().at(cur).down(1.6).label(lb, loc='bottom', fontsize=10, ofst=0.15)) if k!='CP' else d.add(elm.Capacitor(polar=True).at(cur).down(1.6).label(lb, loc='bottom', fontsize=10))
        cur=e.end
    if bottom=='GND': d.add(elm.Ground().at(cur))
    else: d.add(elm.Label().at(cur).label(bottom, loc='bottom', fontsize=11, color='#1a4f8a'))

def title(d, at, s, sub=''):
    d.add(elm.Label().at(at).label(s, fontsize=16, halign='left'))
    if sub: d.add(elm.Label().at((at[0], at[1]-0.6)).label(sub, fontsize=10, halign='left', color='#555'))

# ---------------- Sheet 1: power ----------------
with schemdraw.Drawing(show=False) as d:
    d.config(unit=1.6)
    title(d,(0,13),'dalpr internal UPS, rev A draft - sheet 1/2: power','Car 5 V in -> priority mux -> Pi 5 V;  charger -> 2S supercaps (4.58 V) -> boost 5.1 V -> mux IN2.   Not yet checked by ERC or built.')
    # J1 USB-C
    J=ic(d,(2,9),'J1','USB-C 16P',[],[('VBUS','A4/A9/B4/B9','VIN'),('CC1','A5','CC1'),('CC2','B5','CC2'),('GND','A1/A12/B1/B12','GND')],w=2.6)
    chain(d,(0,6.4),'CC1',[('R','R1 5.1k')]); chain(d,(2.5,6.4),'CC2',[('R','R2 5.1k')])
    chain(d,(5.5,6.4),'VIN',[('Z','D2 SMF5.0A TVS')]); chain(d,(10,6.4),'VIN',[('C','C1 10u 10V')])
    # U3 TPS2121
    U3=ic(d,(19,9),'U3','TPS2121RUXR\nLCSC C485916',
        [('IN1',7,'VIN'),('PR1',6,'PR1'),('OV1',5,'OV1'),('OV2',4,'GND'),('CP2',3,'CP2'),('IN2',2,'VBOOST')],
        [('OUT',1,'5V_PI'),('OUT',8,'5V_PI'),('ST',9,'GND'),('ILIM',10,'ILIM'),('SS',11,'SS'),('GND',12,'GND')])
    chain(d,(13,4.8),'VIN',[('R','R3 20k'),('tap','PR1'),('R','R4 10k')])
    chain(d,(15.5,4.8),'VIN',[('R','R5 47k'),('tap','OV1'),('R','R6 10k')])
    chain(d,(18,4.8),'VBOOST',[('R','R7 24k'),('tap','CP2'),('R','R8 10k')])
    chain(d,(20.5,4.8),'ILIM',[('R','R9 31.6k')]); chain(d,(23,4.8),'SS',[('C','C2 100n')])
    chain(d,(25.5,4.8),'5V_PI',[('C','C3 22u 10V')])
    d.add(elm.Label().at((13,-0.8)).label('Switch to IN2 when VIN < 4.5 V (PR1 < CP2);  IN1 off above 6.0 V (OV1);  I_lim ~3.5 A (this is the fuse: Pi fed via GPIO 5 V)', fontsize=10, halign='left', color='#555'))
    # U1 CN3125
    U1=ic(d,(5,-5.5),'U1','CN3125 (ESOP-8)\nLCSC C559037',
        [('VIN',4,'VIN'),('CE',1,'CE'),('ISET',2,'ISET'),('GND','3,EP','GND')],
        [('TOP',5,'VCAP'),('MID',6,'VMID'),('FB',8,'FB_CHG'),('PG',7,'CAP_OK')])
    chain(d,(0,-10.5),'VIN',[('R','R10 10k')],bottom='CE'); chain(d,(2.5,-10.5),'ISET',[('R','R11 2.37k')])
    chain(d,(5,-10.5),'VIN',[('C','C4 10u')])
    chain(d,(7.5,-10.5),'VCAP',[('R','R12 280k'),('tap','FB_CHG'),('R','R13 100k')])
    d.add(elm.Label().at((7.3,-17.2)).label('(R12 316k = 5.0 V option, DNP)', fontsize=9, halign='left', color='#555'))
    chain(d,(10.5,-10.5),'VCAP',[('CP','C_CAP1 40F 2.7V\nSCCT47B406SRB'),('tap','VMID'),('CP','C_CAP2 40F 2.7V\nSCCT47B406SRB')])
    d.add(elm.Label().at((0,-18.2)).label('Vreg = 1.205 (1 + R12/R13) = 4.58 V (2.29 V/cell: 85 °C rating).  I_chg = 1188 / R11 = 0.5 A.  PG low = caps >= 94 %.', fontsize=10, halign='left', color='#555'))
    # U2 TPS61022
    U2=ic(d,(22,-5.5),'U2','TPS61022RWUR\nLCSC C915088',
        [('VIN',7,'VCAP'),('EN',5,'EN_BOOST'),('MODE',6,'GND'),('GND',1,'GND')],
        [('SW',2,'SW'),('VOUT',3,'VBOOST'),('FB',4,'FB_BST')])
    chain(d,(15.5,-10.5),'VCAP',[('L','L1 1.0u Isat>=9A')],bottom='SW')
    chain(d,(19,-10.5),'VCAP',[('C','C5,C6 2x22u')])
    chain(d,(22.5,-10.5),'VBOOST',[('C','C7-C9 3x22u')])
    chain(d,(26,-10.5),'VBOOST',[('R','R14 750k\n|| C10 100p'),('tap','FB_BST'),('R','R15 100k')])
    d.add(elm.Label().at((0,-18.9)).label('Vout = 0.6 (1 + R14/R15) = 5.1 V.  EN low = output disconnected.', fontsize=10, halign='left', color='#555'))
    d.save(OUT+'ups_schematic_1_power.png', dpi=130)

# ---------------- Sheet 2: control + Pi ----------------
with schemdraw.Drawing(show=False) as d:
    d.config(unit=1.6)
    title(d,(0,13),'dalpr internal UPS, rev A draft - sheet 2/2: control and Pi connection','VIN_OK = car on.  KEEPALIVE = Pi TXD (high while Linux runs).  Boost runs while either is high.  Wake and bleed logic.')
    # VIN_OK
    chain(d,(0,9.5),'VIN',[('R','R16 15k'),('tap','VIN_OK'),('R','R17 22k')])
    chain(d,(3,9.5),'VIN_OK',[('R','R18 1k')],bottom='PWR_OK')
    # TXD filter
    chain(d,(6,9.5),'KEEPALIVE',[('R','R19 10k')],bottom='TXD_F'); chain(d,(8.5,9.5),'TXD_F',[('C','C11 1u')])
    # diode OR
    d.add(elm.Label().at((11.5,10.6)).label('D1 BAT54C (common cathode)', fontsize=11, halign='left'))
    a=d.add(elm.Line().at((11.5,9.5)).right(0.6)); d.add(elm.Label().at((11.5,9.5)).label('VIN_OK', loc='left', fontsize=11, color='#1a4f8a'))
    d1=d.add(elm.Diode().at(a.end).right(1.6))
    b=d.add(elm.Line().at((11.5,8.0)).right(0.6)); d.add(elm.Label().at((11.5,8.0)).label('TXD_F', loc='left', fontsize=11, color='#1a4f8a'))
    d2=d.add(elm.Diode().at(b.end).right(1.6))
    d.add(elm.Line().at(d2.end).up(1.5)); d.add(elm.Dot().at(d1.end))
    e=d.add(elm.Line().at(d1.end).right(1)); d.add(elm.Label().at(e.end).label('EN_BOOST', loc='right', fontsize=11, color='#1a4f8a'))
    chain(d,(19,9.5),'EN_BOOST',[('R','R20 1M')]); chain(d,(21.5,9.5),'EN_BOOST',[('C','C12 100n')])
    # wake logic
    d.add(elm.Label().at((0,4.6)).label('WAKE: pull GPIO3 low when VIN_OK and not TXD_F (Pi halted with the car on)', fontsize=11, halign='left'))
    chain(d,(0.5,2.4),'VIN',[('R','R21 100k')],bottom='KA_N')
    Qc=d.add(elm.NFet(bulk=False).theta(0).at((3.5,1.0)).anchor('drain').label('Q3 BSS138',loc='left',fontsize=10))
    d.add(elm.Line().at(Qc.drain).up(0.6)); d.add(elm.Label().at((3.5,1.6)).label('KA_N',loc='top',fontsize=11,color='#1a4f8a'))
    d.add(elm.Line().at(Qc.gate).right(0.8)); d.add(elm.Label().at((Qc.gate[0]+0.8,Qc.gate[1])).label('TXD_F',loc='right',fontsize=11,color='#1a4f8a'))
    d.add(elm.Ground().at(Qc.source))
    Qb=d.add(elm.NFet(bulk=False).theta(0).at((9,1.6)).anchor('drain').label('Q2 BSS138',loc='left',fontsize=10))
    jp=d.add(elm.Line().at(Qb.drain).up(0.4)); r=d.add(elm.Resistor().at(jp.end).up(1.2).label('R22 100',loc='bottom',fontsize=10))
    j=d.add(elm.Switch().at(r.end).up(1.0).label('JP1 (cut = no wake)',loc='top',fontsize=10))
    d.add(elm.Label().at(j.end).label('WAKE',loc='top',fontsize=11,color='#1a4f8a'))
    d.add(elm.Line().at(Qb.gate).right(0.8)); d.add(elm.Label().at((Qb.gate[0]+0.8,Qb.gate[1])).label('KA_N',loc='right',fontsize=11,color='#1a4f8a'))
    Qa=d.add(elm.NFet(bulk=False).theta(0).at(Qb.source).anchor('drain').label('Q1 BSS138',loc='left',fontsize=10))
    d.add(elm.Line().at(Qa.gate).right(0.8)); d.add(elm.Label().at((Qa.gate[0]+0.8,Qa.gate[1])).label('VIN_OK',loc='right',fontsize=11,color='#1a4f8a'))
    d.add(elm.Ground().at(Qa.source))
    # bleed
    d.add(elm.Label().at((14,3.6)).label('BLEED: drain caps to ~1.3 V when the boost is off', fontsize=11, halign='left'))
    chain(d,(14.2,2.4),'VCAP',[('R','R23 1M')],bottom='BLEED_G')
    Q6=d.add(elm.NFet(bulk=False).theta(0).at((16.6,1.2)).anchor('drain').label('Q4 BSS138',loc='left',fontsize=10))
    d.add(elm.Line().at(Q6.drain).up(0.5)); d.add(elm.Label().at((16.6,1.7)).label('BLEED_G',loc='top',fontsize=11,color='#1a4f8a'))
    d.add(elm.Line().at(Q6.gate).right(0.8)); d.add(elm.Label().at((Q6.gate[0]+0.8,Q6.gate[1])).label('EN_BOOST',loc='right',fontsize=11,color='#1a4f8a'))
    d.add(elm.Ground().at(Q6.source))
    Q5=d.add(elm.NFet(bulk=False).theta(0).at((24,1.2)).anchor('drain').label('Q5 AO3400A',loc='left',fontsize=10))
    rr=d.add(elm.Resistor().at(Q5.drain).up(1.4).label('R24,R25\n2x200 1206',loc='bottom',fontsize=10))
    d.add(elm.Label().at(rr.end).label('VCAP',loc='top',fontsize=11,color='#1a4f8a'))
    d.add(elm.Line().at(Q5.gate).right(0.8)); d.add(elm.Label().at((Q5.gate[0]+0.8,Q5.gate[1])).label('BLEED_G',loc='right',fontsize=11,color='#1a4f8a'))
    d.add(elm.Ground().at(Q5.source))
    # J2 Pi pads
    ic(d,(3,-6.5),'J2','pads to Pi / GPS',[],[
        ('5V_a','1','5V_PI  -> Pi pin 2'),('5V_b','2','5V_PI  -> Pi pin 4'),('GND_a','3','GND  -> Pi pin 6'),
        ('GPS5V','4','5V_PI  -> GPS VCC'),('GPSGND','5','GND  -> GPS GND'),('PWR_OK','6','PWR_OK  -> Pi pin 13 (GPIO27)'),
        ('KEEP','7','KEEPALIVE  <- Pi pin 8 (TXD, spliced on GPS RX wire)'),('WAKE','8','WAKE  -> Pi pin 5 (GPIO3)'),('CAPOK','9','CAP_OK  -> Pi pin 31 (GPIO6, pull-up on Pi)')],w=3.0)
    d.add(elm.Label().at((14,-9.5)).label('Pi settings: power_sense="gpio", power_sense_pin=27,\npower_sense_on_level="high", park_grace_s=3, park_upload_max_s=20.\nEEPROM: WAKE_ON_GPIO=1, POWER_OFF_ON_HALT=0 (defaults).\nenable_uart=1 (already set for the GPS).', fontsize=10, halign='left', color='#555'))
    d.save(OUT+'ups_schematic_2_control.png', dpi=130)
print('ok')
