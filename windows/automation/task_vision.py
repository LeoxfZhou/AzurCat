"""Strict multi-reading recognition of talent controls; no fuzzy choices."""
import re
from collections import Counter
import cv2
from .verification import normalize_label


def talent_label(value):
    # Verified OCR glyph variant of 飓风之眼; this is not fuzzy matching.
    return normalize_label(value).replace('颶', '飓')


def number(ocr,image,roi,label,maximum=999999999):
    reading=ocr.consensus(image,roi)
    value=reading['value'].replace(',','').replace(' ','')
    if not reading['consistent'] or not re.fullmatch(r'\d+',value) or not 0<=int(value)<=maximum:
        raise ValueError(label+'未能多次读取一致')
    return int(value)


def talent_id(ocr,image,roi,talents):
    reading=ocr.consensus(image,roi)
    lookup={}
    for key,talent in talents.items():
        lookup.setdefault(talent_label(talent['name']),[]).append(key)
    raw=reading.get('readings')
    if raw is None:
        raw=[reading['value']]* (2 if reading['consistent'] else 1)
    votes=Counter()
    for text in raw:
        matches=lookup.get(talent_label(text),[])
        if len(matches)==1: votes[matches[0]]+=1
    # Normalize verified glyph variants before voting. A different known
    # talent is contradictory evidence; unknown glyphs never cast a vote.
    if len(votes)==1 and next(iter(votes.values()))>=2:
        return next(iter(votes))
    raise ValueError('天赋名称未精确匹配：'+reading['value']+'；读数：'+' / '.join(raw))


def reset_cost(ocr,image):
    reading=ocr.consensus(image,(465,161,355,29))
    value=reading['value'].replace(' ','').replace(',','')
    match=re.search(r'消耗(\d+)物资',value)
    if not reading['consistent'] or not match or int(match[1])<=0:
        # Green outlined digits interfere with full-sentence OCR. Validate
        # the fixed question independently; the amount is read twice below.
        frames=reading.get('readings',[])
        questions=[re.sub(r'消耗[^物]+物资','消耗<费用>物资',text.replace(' ','').replace(',','，'))
                   for text in frames]
        expected='是否消耗<费用>物资，将天赋还原为初始状态'
        if questions.count(expected)<2:
            raise ValueError('重置费用句子未完整读回，禁止确认')
    # Green numerals can be read as 8 instead of 3 in the full sentence.
    # Locate their full width by color (including five-digit costs), then
    # require independent detector and single-line reads to agree.
    strip=image[160:190,465:820]
    mask=cv2.inRange(cv2.cvtColor(strip,cv2.COLOR_BGR2HSV),(25,95,80),(90,255,255))
    pixels=cv2.findNonZero(mask)
    if pixels is None:raise ValueError('未找到绿色重置费用，禁止确认')
    x,y,w,h=cv2.boundingRect(pixels)
    if w<10 or w>130 or h<8:raise ValueError('重置费用区域异常')
    roi=(465+x-4,160+y-5,w+8,h+10)
    cost=number(ocr,image,roi,'重置费用')
    lines=[''.join(i['text'].strip() for i in items).replace(' ','')
           for items in ocr.variants(image,roi,only_rec=True)]
    if cost<=0 or lines.count(str(cost))<2:raise ValueError('重置费用独立读数冲突，禁止确认')
    return cost


def page_talents(recognizer,image):
    lookup={talent_label(t['name']):key for key,t in recognizer.talents.items()}
    # Only title column, never effect text. Each visible full title is read
    # again in isolation; partially clipped entries are read after scrolling.
    result=[]
    for item in recognizer.ocr.read(image,(852,148,262,430)):
        key=lookup.get(talent_label(item['text']))
        if not key: continue
        x,y,w,h=item['box']
        if not 150<=y<=548 or y+h>575: continue
        if talent_id(recognizer.ocr,image,(int(x)-4,int(y)-3,int(w)+8,int(h)+6),recognizer.talents)!=key:
            raise ValueError('天赋条目读取冲突')
        result.append(key)
    return result


def empty_slots(recognizer,image):
    """Reassemble detector fragments by row, then require exact OCR consensus.

    An empty-slot label may be split into 未 and 得 by the detector. Never
    count fragments, fuzzy strings, clipped labels, or duplicated readings.
    """
    groups=[]
    for item in sorted(recognizer.ocr.read(image,(755,150,90,434)),key=lambda r:r['box'][1]):
        x,y,w,h=item['box'];center=y+h/2
        if not 165<=center<=566:continue
        group=next((g for g in groups if abs(g[0]-center)<14),None)
        if group is None:groups.append([center])
    count=0
    for center, in groups:
        read=recognizer.ocr.consensus(image,(759,int(center)-18,78,36))
        if read['consistent'] and read['value'].replace(' ','')=='未习得':count+=1
    return count


def feed_state(ocr,image,preview=False):
    def exact(roi,pattern,label):
        r=ocr.consensus(image,roi)
        m=re.fullmatch(pattern,r['value'].replace(' ','').upper())
        if not r['consistent'] or not m:raise ValueError(label+'未可靠读齐')
        return tuple(int(x) for x in m.groups())
    skill=exact((852,199,45,27),r'LV\.?(\d)','陪玩技能等级')[0]
    current=ocr.level(image)
    m=re.fullmatch(r'LV\.?(\d+)',current['value'].replace(' ','').upper())
    if not current['consistent'] or not m:raise ValueError('陪玩猫等级未可靠读齐')
    level=int(m[1])
    if preview:
        def delta(roi,label):
            x,y,w,h=roi;crop=image[y:y+h,x:x+w]
            green=cv2.inRange(cv2.cvtColor(crop,cv2.COLOR_BGR2HSV),(25,95,80),(90,255,255))
            if cv2.countNonZero(green)<3:return 0
            return exact(roi,r'\+(\d+)',label)[0]
        skill_delta=delta((896,199,30,27),'技能增加等级')
        level_delta=delta((795,333,40,32),'等级增加值')
        try:base_level=exact((728,331,70,39),r'LV\.?(\d+)','陪玩原等级')[0]
        except ValueError:base_level=exact((730,333,66,35),r'LV\.?(\d+)','陪玩原等级')[0]
        if base_level+level_delta!=level:raise ValueError('陪玩预计等级的两个位置不一致')
        frames=ocr.consensus(image,(981,192,111,40)).get('readings',[])
        progress=[]
        for text in frames:
            text=text.replace(' ','').upper()
            m=re.fullmatch(r'EXP[:：](\d+)[\[（(LI]?\+(\d+)[\]）)]?/(\d+)',text)
            plain=re.fullmatch(r'EXP[:：](\d+)/(\d+)',text)
            if m:progress.append(tuple(map(int,m.groups())))
            elif plain:progress.append((int(plain[1]),0,int(plain[2])))
        from collections import Counter
        counts=Counter(progress)
        if not counts or counts.most_common(1)[0][1]<2:raise ValueError('陪玩技能经验预览未读齐')
        old,bonus,cap=counts.most_common(1)[0][0]
        skill_exp=old+bonus-(cap if skill_delta else 0)
        if skill+skill_delta==3:skill_exp=0
        if skill_exp<0:raise ValueError('陪玩技能经验预览冲突')
        if base_level==30:return dict(level=30,skill=skill+skill_delta,experience=0,skill_exp=skill_exp)
        strip=image[338:366,1090:1255]
        mask=cv2.inRange(cv2.cvtColor(strip,cv2.COLOR_BGR2HSV),(25,95,80),(90,255,255))
        pixels=cv2.findNonZero(mask)
        if pixels is None:raise ValueError('缺少陪玩预期经验')
        x,y,w,h=cv2.boundingRect(pixels)
        digits=mask[y:y+h,x:x+w]
        digits=cv2.resize(digits,None,fx=5,fy=5,interpolation=cv2.INTER_NEAREST)
        digits=cv2.copyMakeBorder(digits,20,20,20,20,cv2.BORDER_CONSTANT,value=0)
        digits=cv2.cvtColor(digits,cv2.COLOR_GRAY2BGR)
        readings=[''.join(item['text'] for item in ocr.read(digits,(0,0,digits.shape[1],digits.shape[0]),only_rec=line)).replace(' ','')
                  for line in (False,True)]
        if readings[0]==readings[1] and re.fullmatch(r'\d+',readings[0]):
            experience=int(readings[0])
        else:
            experience=number(ocr,image,(1090+x-4,338+y-4,w+8,h+8),'陪玩预期经验')
        rarity=ocr.consensus(image,(10,557,150,50))
        if not rarity['consistent']:raise ValueError('陪玩稀有度未确认')
        from .task_growth import projected_experience
        level,experience=projected_experience(rarity['value'].strip().upper(),base_level,experience,level)
        return dict(level=level,skill=skill+skill_delta,experience=experience,skill_exp=skill_exp)
    if level==30:
        reading=ocr.consensus(image,(1145,338,111,28))
        valid=reading['consistent'] and re.fullmatch(r'EXP[:：]\+?\d+/MAX',reading['value'].replace(' ','').upper())
        if not valid:
            from .recognition import ROOT
            template=cv2.imread(str(ROOT/'automation/resource/recognition_samples/tasks/feed-max-exp.png'))
            crop=image[338:366,1145:1256]
            valid=template is not None and template.shape==crop.shape and float(cv2.absdiff(template,crop).mean())<8
        if not valid:raise ValueError('满级陪玩经验上限未可靠读回')
        experience,cap=0,0
    else:
        try:experience,cap=exact((1090,333,170,38),r'EXP[:：](\d+)/(\d+)','陪玩等级经验')
        except ValueError:
            # The crop may include no colon, ASCII colon or a full-width colon.
            # Vote on parsed numbers, never repair or guess a digit.
            from collections import Counter
            reading=ocr.consensus(image,(1130,338,126,28))
            parsed=[]
            for text in reading.get('readings',[]):
                match=re.fullmatch(r'(?:EXP[:：]|[:：])?(\d+)/(\d+)',text.replace(' ','').upper())
                if match:parsed.append(tuple(map(int,match.groups())))
            votes=Counter(parsed)
            if not votes or votes.most_common(1)[0][1]<2:
                raise ValueError('陪玩等级经验未可靠读齐')
            experience,cap=votes.most_common(1)[0][0]
        if not 0<=experience<cap:raise ValueError('陪玩等级经验超过当前等级上限')
    try:
        skill_exp,skill_cap=exact((981,192,111,40),r'EXP[:：](\d+)/(\d+)','陪玩技能经验')
    except ValueError:
        # Thin white '1/' is often fused into 'V' by grayscale OCR. Isolate
        # the actual white digits; require detector and line readers to agree.
        gray=cv2.cvtColor(image[197:229,980:1070],cv2.COLOR_BGR2GRAY)
        _,mask=cv2.threshold(gray,230,255,cv2.THRESH_BINARY)
        mask=cv2.resize(mask,None,fx=5,fy=5,interpolation=cv2.INTER_NEAREST)
        mask=cv2.copyMakeBorder(mask,20,20,20,20,cv2.BORDER_CONSTANT,value=0)
        pixels=cv2.cvtColor(mask,cv2.COLOR_GRAY2BGR)
        readings=[''.join(x['text'] for x in ocr.read(pixels,(0,0,pixels.shape[1],pixels.shape[0]),only_rec=line)).replace(' ','')
                  for line in (False,True)]
        match=re.fullmatch(r'(\d+)/(\d+)',readings[0])
        if readings[0]!=readings[1] or not match:raise ValueError('陪玩技能经验未可靠读齐')
        skill_exp,skill_cap=map(int,match.groups())
    if skill_cap!={1:1,2:3,3:0}.get(skill) or not (0<=skill_exp<skill_cap or skill_exp==skill_cap==0):
        raise ValueError('陪玩技能经验与等级上限冲突')
    return dict(level=level,skill=skill,experience=experience,cap=cap,skill_exp=skill_exp,skill_cap=skill_cap)


def feed_confirmation(ocr,image):
    for roi,kind,expected in (
        ((443,306,417,47),'rarity','列表中有SSR以上的指挥喵，是否确定？'),
        ((410,285,490,90),'max_level','指挥喵已满级，陪玩将不会获得指挥喵经验，是否确定？')):
        r=ocr.consensus(image,roi)
        text=r['value'].replace(' ','').replace('的的','的').replace('?','？')
        if r['consistent'] and text==expected:return kind
    return None


def feed_material_busy(ocr,image):
    r=ocr.consensus(image,(410,285,490,90))
    values=r.get('readings') or [r['value']]*(2 if r['consistent'] else 1)
    values=[v.replace(' ','').replace('?','？').replace('編','编') for v in values]
    return any(values.count(expected)>=2 for expected in (
        '正在编队中，是否让指挥喵休息？',
        '该指挥喵正在大舰队作战首领战编队中，是否确认将该指挥喵移出编队？'))
