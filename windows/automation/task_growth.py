"""Per-level cat experience, checked against Wiki and live preview/readback.
Source: https://wiki.biligame.com/blhx/指挥喵 (2026-10-09, experience tables).
Values are cost from level N to N+1, indexed by N-1.
"""
COSTS={
'SSR':(100,200,400,700,1100,1600,2300,3200,4300,5600,7100,8900,11000,13400,16100,19100,22500,26300,30500,35100,40100,45700,51900,58700,66100,74100,82900,92500,102900),
'SR':(100,200,300,400,600,900,1300,1800,2400,3200,4200,5400,6800,8400,10300,12500,15000,17800,20900,24400,28300,32600,37300,42600,48500,55000,62100,70000,78700),
'R':(100,200,300,400,500,600,800,1100,1500,2000,2600,3400,4400,5600,7000,8600,10500,12700,15200,18000,21100,24600,28500,32800,37500,42600,48300,54600,61500)}

def projected_experience(rarity,level,total,displayed_level):
    if rarity not in COSTS or not 1<=level<=30 or total<0:raise ValueError('经验表输入无效')
    while level<30 and total>=COSTS[rarity][level-1]:
        total-=COSTS[rarity][level-1];level+=1
    if level!=displayed_level:raise ValueError('陪玩经验表与游戏预计等级不一致')
    return level,0 if level==30 else total
