// SPDX-License-Identifier: GPL-3.0-or-later
(() => {
  'use strict';
  const root=document.getElementById('trap-rail-demo');
  const ui={listMode:'all',view:'portal',slot:0,coop:false,page:'display',snapshot:null,dirty:false,sequence:-1,prefs:{}};
  const slotNames={0:'Player 1',3:'Player 2',1:'Trap',2:'Item',9:'Vehicle'};
  const images=new Map();let bridge=null;let previous='';
  let selectPopup=null;
  function closeSelect(){if(selectPopup){const select=selectPopup.select;selectPopup.node.remove();selectPopup=null;select.focus({preventScroll:true});}}
  function chooseSelect(){if(!selectPopup)return;const {select,index}=selectPopup;select.selectedIndex=index;select.dispatchEvent(new Event('change',{bubbles:true}));closeSelect();}
  function moveSelect(step){if(!selectPopup)return;const popup=selectPopup;popup.index=Math.max(0,Math.min(popup.select.options.length-1,popup.index+step));[...popup.node.children].forEach((node,index)=>node.setAttribute('aria-selected',String(index===popup.index)));popup.node.children[popup.index]?.scrollIntoView({block:'nearest'});}
  // Browser select popups are separate native windows. In embedded mode, draw
  // their option list in this same page so it is captured in the game texture.
  document.addEventListener('mousedown',event=>{
    if(!ui.snapshot?.embedded)return;
    const select=event.target.closest('select');
    if(!select){if(selectPopup&&!selectPopup.node.contains(event.target))closeSelect();return;}
    event.preventDefault();event.stopPropagation();
    const same=selectPopup?.select===select;closeSelect();if(same)return;
    openSelect(select);
  },true);
  // The option list, drawn in the page: used for the mouse in the game frame and for A on a controller.
  function openSelect(select){
    select.focus({preventScroll:true});const node=document.createElement('div');node.className='embedded-options';node.setAttribute('role','listbox');
    const rect=select.getBoundingClientRect();node.style.left=rect.left+'px';node.style.width=rect.width+'px';
    for(const [index,option] of [...select.options].entries()){
      const item=document.createElement('button');item.type='button';item.textContent=option.text;item.setAttribute('role','option');item.setAttribute('aria-selected',String(index===select.selectedIndex));
      item.onclick=()=>{selectPopup.index=index;chooseSelect();};node.append(item);
    }
    root.append(node);const height=Math.min(node.scrollHeight,260);node.style.top=(rect.bottom+height<innerHeight-12?rect.bottom+4:Math.max(12,rect.top-height-4))+'px';
    selectPopup={node,select,index:select.selectedIndex};moveSelect(0);
  }
  const search=root.querySelector('[data-search]');
  const icon=()=>window.lucide?.createIcons({attrs:{width:18,height:18}});
  const collection=kind=>ui.snapshot?.collections?.[String(kind)]||[];
  const selected=kind=>collection(kind).find(item=>(item.state&2)!==0);
  const kind=()=>ui.slot===3?0:ui.slot;
  // SuperChargers has a vehicle slot (collection 9) in place of Trap Team's trap slot.
  const superchargers=()=>ui.snapshot?.title==='superchargers';
  const slotOrder=()=>superchargers()?(ui.coop?[0,3,9,2]:[0,9,2]):(ui.coop?[0,3,1,2]:[0,1,2]);
  const words=category=>category===2?['item','Choose an item','Search items…','Create an item','Create item']:category===9?['vehicle','Choose a vehicle','Search vehicles…','Create a vehicle','Create vehicle']:['figure','Choose a Skylander','Search Skylanders…','Create a Skylander','Create figure'];
  // Swapper halves share a player: state bit 4 marks the bottom half under the top.
  const isTop=item=>item?.detail==='Swapper top half';
  const halves=slot=>{const list=collection(slot);return {main:list.find(item=>(item.state&6)===2),bottom:list.find(item=>(item.state&4)!==0)};};
  const halfName=name=>name.replace(/ \((Top|Bottom)\)$/,'');
  // A mixed swapper takes the first word of its top and the second of its bottom, as the
  // game names it: Wash Buckler on top of Free Ranger is Wash Ranger.
  const SWAPPERS=['Blast Zone','Boom Jet','Doom Stone','Fire Kraken','Free Ranger','Freeze Blade','Grilla Drilla','Hoot Loop','Magna Charge','Night Shift','Rattle Shake','Rubble Rouser','Spy Rise','Stink Bomb','Trap Shadow','Wash Buckler'];
  const swapperName=(top,bottom)=>{const a=halfName(top),b=halfName(bottom);const base=name=>SWAPPERS.find(entry=>name===entry||name.endsWith(' '+entry));
    const t=base(a),u=base(b);if(!t||!u)return a+' + '+b;if(t===u)return a;return t.split(' ')[0]+' '+u.split(' ')[1];};
  const slotLabel=slot=>{if(slot!==0&&slot!==3)return selected(slot)?.name;const {main,bottom}=halves(slot);
    if(bottom)return isTop(main)?swapperName(main.name,bottom.name):'? + '+halfName(bottom.name);return isTop(main)?halfName(main.name)+' + ?':main?.name;};
  const send=(verb,...args)=>bridge?.command([verb,...args].join(' '));
  // A figure without a picture gets a lettered tile instead of a blank card.
  function placeholder(name){const tile=document.createElement('span');tile.className='placeholder';tile.setAttribute('aria-hidden','true');
    tile.textContent=(name||'?').split(/[\s-]+/).filter(Boolean).slice(0,2).map(word=>word[0]).join('').toUpperCase();return tile;}
  function portrait(cell,name){
    const image=document.createElement('img');image.alt='';
    const missing=()=>{if(!name){image.hidden=true;return;}if(image.isConnected)image.replaceWith(placeholder(name));else setTimeout(()=>image.isConnected?image.replaceWith(placeholder(name)):image.hidden=true,0);};
    if(cell<0){if(name)return placeholder(name);image.hidden=true;return image;}
    if(images.has(cell))image.src=images.get(cell);
    else if(bridge)bridge.portrait(cell,value=>{if(value){images.set(cell,value);image.src=value;}else{images.set(cell,'');missing();}});
    if(images.get(cell)==='')return name?placeholder(name):(image.hidden=true,image);
    return image;
  }
  function button(className,label){const result=document.createElement('button');result.type='button';result.className=className+' cursor-interaction';if(label)result.setAttribute('aria-label',label);return result;}
  function slots(){
    const strip=root.querySelector('.slot-strip');strip.replaceChildren();strip.classList.toggle('coop',ui.coop);
    for(const slot of slotOrder()){
      const item=slot===0||slot===3?halves(slot).main||halves(slot).bottom:selected(slot);const title=slotLabel(slot)||'Empty';const card=button('slot',slotNames[slot]+': '+title);card.setAttribute('aria-pressed',String(ui.slot===slot));
      let cell=item?.portrait??-1;if(slot===1&&item&&cell<0)cell=ui.snapshot?.elements?.[item.element]?.portrait??-1;
      const occupied=item||title!=='Empty';if(cell>=0||occupied)card.append(portrait(cell,item?.name||(occupied?title:'')));else{card.classList.add('is-empty');const empty=document.createElement('span');empty.className='empty';empty.innerHTML='<i data-lucide="orbit" aria-hidden="true"></i>';card.append(empty);}
      const label=document.createElement('span');label.textContent=slotNames[slot];const name=document.createElement('span');name.className='slot-name';name.textContent=title;card.append(label,name);
      card.onclick=()=>{ui.slot=slot;search.value='';root.querySelector('.figure-creator').hidden=true;render();};strip.append(card);
    }
    root.querySelector('[data-coop]').textContent=ui.coop?'− Remove player 2':'+ Add player 2';
    const player=ui.slot===0||ui.slot===3;const {main,bottom}=player?halves(ui.slot):{};const swapper=player&&(isTop(main)||!!bottom);
    root.querySelector('[data-remove]').textContent=ui.slot===1?'Eject trap':ui.slot===2?'Remove item':ui.slot===9?'Remove vehicle':swapper?'Remove swapper':'Remove figure';
    root.querySelector('[data-remove-top]').hidden=!(swapper&&isTop(main));root.querySelector('[data-remove-bottom]').hidden=!(swapper&&bottom);
  }
  function traps(){
    const elementGrid=root.querySelector('.element-grid');elementGrid.replaceChildren();
    const current=selected(1);
    for(const element of ui.snapshot?.elements||[]){
      const card=button('element-button','Place empty '+element.name+' trap');card.setAttribute('aria-pressed',String(current?.capture===0&&current.element===element.index));card.append(portrait(element.portrait));
      const label=document.createElement('span');label.textContent=element.name;card.append(label);card.onclick=()=>send('portal',12,element.index);elementGrid.append(card);
    }
    const grid=root.querySelector('.capture-list');grid.replaceChildren();
    const captures=collection(1).filter(item=>(item.state&1)&&item.capture!==0).sort((a,b)=>a.element-b.element||a.index-b.index);
    for(const item of captures){
      const card=button('capture-tile','Insert '+item.detail+' trap: '+item.name);card.setAttribute('aria-pressed',String(!!(item.state&2)));
      const image=portrait(item.portrait>=0?item.portrait:ui.snapshot.elements[item.element]?.portrait??-1);image.className='villain-portrait';
      const label=document.createElement('span');label.className='villain-name';label.textContent=item.name;
      const element=document.createElement('span');element.className='villain-element';element.append(portrait(ui.snapshot.elements[item.element]?.portrait??-1));const text=document.createElement('span');text.textContent=item.detail;element.append(text);card.append(image,label,element);card.onclick=()=>send('portal',1,item.index);grid.append(card);
    }
    if(!captures.length){const empty=document.createElement('p');empty.className='no-results';empty.textContent='Captured villains appear here after an in-game capture.';grid.append(empty);}
  }
  const checkMark=card=>{const check=document.createElement('span');check.className='selected-mark';check.innerHTML='<i data-lucide="check" aria-hidden="true"></i>';card.append(check);};
  // A figure on the portal for the other player can't be placed twice: show whose it is.
  const otherPlayer=item=>{if(ui.slot!==0&&ui.slot!==3)return null;const other=ui.slot===3?0:3;if(other===3&&!ui.coop)return null;
    const entry=collection(other)[item.index];return entry&&(entry.state&2||entry.state&4)?slotNames[other]:null;};
  const takenBy=(card,owner)=>{card.disabled=true;card.classList.add('taken');const tag=document.createElement('span');tag.className='taken-by';tag.textContent=owner;card.append(tag);card.setAttribute('aria-label',card.getAttribute('aria-label')+' (on the portal for '+owner+')');};
  // Favourites first, then recently placed, by name within the current collection (per-user, outside the repo).
  const prefList=(field,category)=>ui.prefs?.[field]?.[String(category)]||[];
  const applyPrefs=text=>{try{ui.prefs=JSON.parse(text)||{};}catch{return;}render();};
  // All / Favourites / Recent tabs switch what the figure list shows, so favourites
  // never push the full collection further down.
  function quickRow(category){
    const row=root.querySelector('[data-quick]');const tabs=root.querySelector('[data-list-tabs]');const grid=root.querySelector('.portrait-grid');row.replaceChildren();
    const list=collection(ui.slot);const favourites=prefList('favourites',category);
    const recent=prefList('recent',category).filter(name=>!favourites.includes(name));
    const chipFor=(name,favourite)=>{
      // A swapper combination is saved as "Top half name + Bottom half name".
      const parts=name.split(' + ').map(part=>list.find(entry=>entry.name===part));if(parts.some(part=>!part)||parts.length>2)return null;
      const item=parts[0];const shown=parts.length===2?swapperName(parts[0].name,parts[1].name):name;
      const placed=parts.every(part=>part.state&2);const chip=button('figure','Place '+shown+' in '+slotNames[ui.slot]);chip.setAttribute('aria-pressed',String(placed));
      chip.append(portrait(item.portrait,shown));const label=document.createElement('span');label.textContent=shown;chip.append(label);if(placed)checkMark(chip);
      const owner=parts.map(otherPlayer).find(Boolean);if(owner){takenBy(chip,owner);return chip;}
      chip.onclick=()=>parts.length===2?placeCombo(category,parts):place(category,item);return chip;
    };
    const chips={favourites:favourites.map(name=>chipFor(name,true)).filter(Boolean),recent:recent.map(name=>chipFor(name,false)).filter(Boolean).slice(0,8)};
    const searching=!!search.value.trim();
    if(searching||!chips[ui.listMode]?.length)ui.listMode='all';
    for(const tab of tabs.querySelectorAll('[data-mode]')){
      const mode=tab.dataset.mode;tab.hidden=mode!=='all'&&!chips[mode].length;
      tab.setAttribute('aria-selected',String(mode===ui.listMode));tab.classList.toggle('active',mode===ui.listMode);
      tab.onclick=()=>{ui.listMode=mode;quickRow(category);};
    }
    tabs.hidden=searching||(!chips.favourites.length&&!chips.recent.length);
    // Favourites and Recent use the same cards and grid as All.
    if(ui.listMode!=='all')grid.replaceChildren(...chips[ui.listMode]);
    row.hidden=true;
  }
  function place(category,item){send('portal',category===9?17:category===2?8:ui.slot===3?6:0,item.index);bridge?.placed(category,item.name,applyPrefs);}
  // Top half first, then the bottom half under it, as when placing them one at a time.
  function placeCombo(category,parts){for(const part of parts)send('portal',ui.slot===3?6:0,part.index);bridge?.placed(category,parts.map(part=>part.name).join(' + '),applyPrefs);}
  // The favourite and an odd action out (Remove, so the two Lift buttons pair) take a whole row.
  function tidyActions(){const shown=[...root.querySelectorAll('.slot-actions .text-button:not(.coop-button)')].filter(node=>!node.hidden);
    const favourite=shown.find(node=>node.matches('[data-favourite]'));const rest=shown.filter(node=>node!==favourite);
    if(favourite)favourite.classList.add('wide');rest.forEach((node,index)=>node.classList.toggle('wide',rest.length%2===1&&index===0));}
  function favouriteButton(category){
    const node=root.querySelector('[data-favourite]');const player=ui.slot===0||ui.slot===3;const {main,bottom}=player?halves(ui.slot):{};
    const item=player?main||bottom:selected(ui.slot);node.hidden=!item;if(!item)return;
    // A full swapper (top and bottom) is favourited as that combination.
    const combo=player&&isTop(main)&&bottom;const key=combo?main.name+' + '+bottom.name:item.name;
    const on=prefList('favourites',category).includes(key);
    const shown=combo?swapperName(main.name,bottom.name):item.detail?.startsWith('Swapper ')?halfName(item.name):item.name;
    node.textContent=(on?'★ Unfavourite ':'☆ Favourite ')+shown;node.title=shown;
    node.setAttribute('aria-label',(on?'Unfavourite ':'Favourite ')+node.title);
    node.onclick=()=>bridge?.toggleFavourite(category,key,applyPrefs);
  }
  function figures(){
    const category=kind();const list=collection(ui.slot).filter(item=>item.name.toLowerCase().includes(search.value.trim().toLowerCase()));
    const text=words(category);root.querySelector('[data-collection-title]').textContent=text[1];root.querySelector('[data-current-slot]').textContent=slotNames[ui.slot];search.placeholder=text[2];
    const grid=root.querySelector('.portrait-grid');grid.replaceChildren();
    // A swapper is one card; choosing it opens its Top half / Bottom half choice beneath.
    const swappers=new Map();const entries=[];
    for(const item of list){
      if(!item.detail.startsWith('Swapper ')){entries.push({item});continue;}
      const name=halfName(item.name);let group=swappers.get(name);
      if(!group){group={name,halves:{}};swappers.set(name,group);entries.push({group});}
      group.halves[isTop(item)?'top':'bottom']=item;
    }
    // Swappers sit among the other Skylanders in name order.
    const nameOf=entry=>entry.item?entry.item.name:entry.group.name;entries.sort((a,b)=>nameOf(a).localeCompare(nameOf(b)));
    for(const {item,group} of entries){
      if(item){const card=button('figure','Place '+item.name+' in '+slotNames[ui.slot]);card.setAttribute('aria-pressed',String(!!(item.state&2)));card.append(portrait(item.portrait,item.name));const label=document.createElement('span');label.textContent=item.name;card.append(label);
        if(item.state&2)checkMark(card);const owner=otherPlayer(item);if(owner)takenBy(card,owner);else card.onclick=()=>place(category,item);grid.append(card);continue;}
      const {top,bottom}=group.halves;const shown=top||bottom;const open=ui.swapperOpen===group.name;const placed=[top,bottom].some(half=>half&&half.state&2);
      const card=button('figure swapper-card','Choose a half of '+group.name);card.setAttribute('aria-pressed',String(placed));card.setAttribute('aria-expanded',String(open));
      card.append(portrait(shown.portrait,group.name));const label=document.createElement('span');label.textContent=group.name;card.append(label);
      if(placed)checkMark(card);
      card.onclick=()=>{ui.swapperOpen=open?null:group.name;figures();icon();const first=root.querySelector('.half-choice button');if(!open&&first)focus(first);};
      // The card and its pop-up share a cell, so the pop-up sits over the card.
      const cell=document.createElement('div');cell.className='swapper-cell';cell.append(card);grid.append(cell);
      if(open){const choice=document.createElement('div');choice.className='half-choice';choice.setAttribute('role','group');choice.setAttribute('aria-label',group.name+' halves');
        for(const [key,text] of [['top','Top half'],['bottom','Bottom half']]){const half=group.halves[key];const option=button('half-option',half?'Place '+group.name+' '+text.toLowerCase()+' in '+slotNames[ui.slot]:undefined);
          option.textContent=text;const owner=half&&otherPlayer(half);option.disabled=!half||!!owner;if(owner)option.textContent=text+' ('+owner+')';if(half&&!owner){option.setAttribute('aria-pressed',String(!!(half.state&2)));option.onclick=()=>{ui.swapperOpen=null;place(category,half);figures();icon();focus(card.isConnected?card:root.querySelector('[aria-label="Choose a half of '+group.name+'"]'));};}choice.append(option);}
        cell.append(choice);}
    }
    if(!list.length){const empty=document.createElement('p');empty.className='no-results';empty.textContent='Create or import a '+text[0]+' to start your collection.';grid.append(empty);}
    const selector=root.querySelector('#trap-create-character');const saved=selector.value;selector.replaceChildren();
    for(const item of ui.snapshot?.creation||[]){if(item.kind!==category)continue;const option=document.createElement('option');option.value=String(item.index);option.textContent=item.name;selector.append(option);}if([...selector.options].some(option=>option.value===saved))selector.value=saved;
    quickRow(category);favouriteButton(category);tidyActions();
    root.querySelector('.figure-creator h3').textContent=text[3];root.querySelector('label[for="trap-create-character"]').textContent=category===9?'Vehicle':category===2?'Item':'Character';root.querySelector('[data-add]').textContent=text[4];
  }
  function render(){
    const focused=document.activeElement?.getAttribute('aria-label');
    root.querySelector('.portal-panel').hidden=ui.view!=='portal';root.querySelector('.settings-panel').hidden=ui.view!=='settings';
    root.querySelectorAll('[data-view]').forEach(node=>{const active=node.dataset.view===ui.view&&(!node.dataset.page||node.dataset.page===ui.page);node.classList.toggle('is-current',active);node.setAttribute('aria-expanded',String(active));});
    root.querySelectorAll('[data-settings-page]').forEach(node=>node.hidden=node.dataset.settingsPage!==ui.page);
    root.querySelector('[data-setting-title]').textContent={display:'Display',graphics:'Graphics',controls:'Controls',audio:'Audio'}[ui.page];
    const old=root.querySelector('[data-setting-icon]');const next=document.createElement('i');next.dataset.settingIcon='';next.dataset.lucide={display:'monitor',graphics:'sliders-horizontal',controls:'gamepad-2',audio:'volume-2'}[ui.page];next.setAttribute('aria-hidden','true');old.replaceWith(next);
    slots();const isTrap=ui.slot===1;
    root.querySelector('.trap-browser').hidden=!isTrap;root.querySelector('.portrait-grid').hidden=isTrap;root.querySelector('.search').hidden=isTrap;root.querySelector('.collection-actions').hidden=isTrap;if(isTrap){root.querySelector('[data-quick]').hidden=true;root.querySelector('[data-list-tabs]').hidden=true;root.querySelector('[data-favourite]').hidden=true;tidyActions();}root.querySelector('.section-title').hidden=isTrap;
    if(isTrap)traps();else figures();icon();
    if(focused){const match=[...root.querySelectorAll('button')].find(node=>node.getAttribute('aria-label')===focused);if(match){match.focus({preventScroll:true});mark(match);}}
  }
  function initializeSettings(settings){
    // A resolution or quality choice waiting for its restart is kept; the rest follows the game.
    for(const [id,key] of [['trap-demo-res','resolution'],['trap-demo-quality','quality'],['trap-demo-fps','framePolicy'],['trap-demo-glyphs','glyphs']]){
      if(ui.dirty&&(key==='resolution'||key==='quality'))continue;
      const node=root.querySelector('#'+id);if(document.activeElement!==node)node.selectedIndex=settings[key]??0;
    }
    root.querySelector('#trap-demo-fullscreen').checked=!!settings.fullscreen;root.querySelector('#trap-demo-counter').checked=!!settings.counter;root.querySelector('#trap-demo-audio').value=String(settings.volume??50);root.querySelector('[data-volume]').textContent=(settings.volume??50)+'%';
  }
  function receive(text){
    let snapshot;try{snapshot=JSON.parse(text);}catch{return;}if(snapshot.version!==1)return;
    const opened=snapshot.visible&&!ui.visible;ui.visible=!!snapshot.visible;
    if(!ui.visible)closeSelect();
    const badge=root.querySelector('[data-fps-readout]');const ms=Number(snapshot.frameTimeMs)||0;
    badge.hidden=!!snapshot.embedded||!snapshot.settings?.counter;
    badge.textContent=ms>0?`${Math.round(1000/ms)} FPS  ${ms.toFixed(1)} ms`:'— FPS';
    if(snapshot.collections){const comparable=JSON.stringify([snapshot.title,snapshot.collections,snapshot.elements,snapshot.creation,snapshot.status]);ui.snapshot=snapshot;root.classList.toggle('superchargers',superchargers());if(!slotOrder().includes(ui.slot))ui.slot=0;if(comparable!==previous){previous=comparable;ui.coop=ui.coop||!!selected(3);render();}initializeSettings(snapshot.settings||{});updateHints();}
    if(snapshot.inputSequence!==ui.sequence){ui.sequence=snapshot.inputSequence;for(const key of snapshot.keys||[])if(key>0)navigate(key);}
    if(opened)setTimeout(enterPanel,0);
  }
  // Controller and keyboard navigation. Keys from the host: 1-4 up/down/left/right, 5 activate,
  // 6 close the overlay (Start/Select), 7 back (B), 8 left side: tab rail (LB), 9 right side: open panel (RB).
  const tabs=()=>[...root.querySelectorAll('.rail [data-view],.rail [data-quit]')];
  const currentTab=()=>tabs().find(node=>node.dataset.view===ui.view&&(!node.dataset.page||node.dataset.page===ui.page))||tabs()[0];
  const openPanel=()=>root.querySelector(ui.view==='portal'?'.portal-panel':'.settings-panel');
  const usable=node=>!node.disabled&&node.getClientRects().length&&!node.closest('[hidden]');
  // The corner X and the search box are mouse/keyboard only: a controller backs out with B.
  const targets=area=>[...area.querySelectorAll('button,input,select')].filter(node=>usable(node)&&!node.matches('[data-close],[data-search]'));
  const remembered=new Map(); // panel → last focused control, restored by RB
  const identity=node=>node.id||node.getAttribute('aria-label')||node.textContent.trim();
  const panelKey=()=>ui.view==='portal'?'portal':'settings:'+ui.page;
  // Marks which zone (tabs or panel) has the controller; no button hint bar is shown.
  function updateHints(){
    const active=document.activeElement;const inRail=!!active?.closest('.rail');
    root.classList.toggle('zone-rail',inRail);root.classList.toggle('zone-panel',!inRail&&!!active?.closest('.portal-panel,.settings-panel'));
  }
  // The overlay window may not hold OS focus while the game does, so :focus is unreliable:
  // the controller highlight is a class on the current control.
  function mark(node){root.querySelectorAll('.pad-current').forEach(other=>other!==node&&other.classList.remove('pad-current'));node?.classList.add('pad-current');updateHints();}
  // scrollIntoView ignores a sticky panel header, so a control reached by
  // scrolling up could sit underneath it; nudge the panel until it is clear.
  function unhide(node){
    const panel=node.closest('.portal-panel,.settings-panel');const head=panel?.querySelector(':scope > .head');
    if(!head||head.contains(node)||getComputedStyle(head).position!=='sticky')return;
    const hidden=head.getBoundingClientRect().bottom-node.getBoundingClientRect().top+8;if(hidden>0)panel.scrollTop-=hidden;
  }
  function focus(node){
    if(!node)return;root.classList.add('pad-focus');node.focus({preventScroll:true});mark(node);node.scrollIntoView({block:'nearest',inline:'nearest'});unhide(node);
    if(!node.closest('.rail'))remembered.set(panelKey(),identity(node));
  }
  function openTab(tab){if(!tab)return;if(!tab.matches('[data-quit]'))tab.click();focus(tab);}
  function enterPanel(){
    const area=openPanel();if(!area||area.hidden){focus(currentTab());return;}
    const list=targets(area);const last=remembered.get(panelKey());const pressed=area.querySelector('[aria-pressed="true"]');
    focus(list.find(node=>identity(node)===last)||(pressed&&usable(pressed)?pressed:list[0]));
  }
  function nearest(nodes,active,key){
    const rect=active.getBoundingClientRect();const x=rect.x+rect.width/2,y=rect.y+rect.height/2;let best=null,score=Infinity;
    // Sideways offset is the gap between the two spans (0 when they overlap), so a small
    // control just below a wide one is preferred over a centred one further away. Anything in
    // line (gap 0) beats every diagonal, so left/right stays in its row however far the next item is.
    // Left/right never leave the row: past the left edge goes to the tabs, the right edge stops.
    const gap=(a0,a1,b0,b1)=>Math.max(0,Math.max(a0,b0)-Math.min(a1,b1));
    for(const node of nodes){if(node===active)continue;const r=node.getBoundingClientRect();const dx=r.x+r.width/2-x,dy=r.y+r.height/2-y;const forward=key===1?-dy:key===2?dy:key===3?-dx:dx;if(forward<4)continue;const cross=key<3?gap(rect.left,rect.right,r.left,r.right):gap(rect.top,rect.bottom,r.top,r.bottom);if(key>2&&cross>0)continue;const candidate=(cross>0?1e6:0)+forward+cross*2.5;if(candidate<score){best=node;score=candidate;}}
    return best;
  }
  function adjust(node,step){
    if(node instanceof HTMLSelectElement){const count=node.options.length;if(!count)return;node.selectedIndex=(node.selectedIndex+step+count)%count;node.dispatchEvent(new Event('change',{bubbles:true}));}
    else if(node.type==='range'){const value=Math.min(Number(node.max),Math.max(Number(node.min),Number(node.value)+step*5));node.value=String(value);node.dispatchEvent(new Event('input',{bubbles:true}));node.dispatchEvent(new Event('change',{bubbles:true}));}
  }
  function back(){
    const creator=root.querySelector('.figure-creator');
    if(!creator.hidden&&creator.contains(document.activeElement)){creator.hidden=true;focus(root.querySelector('[data-add]'));return;}
    if(openPanel()?.contains(document.activeElement)){focus(currentTab());return;}
    send('close');
  }
  function navigate(key){
    if(selectPopup){if(key>=1&&key<=4)moveSelect(key===1||key===3?-1:1);else if(key===5)chooseSelect();else closeSelect();return;}
    if(key===6){send('close');return;}
    if(key===7){back();return;}
    if(key===8){focus(currentTab());return;}
    if(key===9){enterPanel();return;}
    const active=document.activeElement;const inRail=!!active?.closest('.rail');const area=openPanel();
    if(!active||active===document.body||!root.contains(active)){enterPanel();return;}
    if(inRail){
      if(key===1||key===2){const list=tabs();const index=list.indexOf(active);openTab(list[Math.min(list.length-1,Math.max(0,index+(key===2?1:-1)))]);return;}
      if(active.matches('[data-quit]')){if(key===5)active.click();return;}
      if(key===4||key===5)enterPanel();
      return;
    }
    // A slider only changes after A selects it: left/right then adjust it, and A, B or
    // up/down let go of it, so moving through the page never changes the volume by accident.
    if(active.type==='range'){
      const editing=active.classList.contains('editing');
      if(key===5){active.classList.toggle('editing',!editing);updateHints();return;}
      if(editing&&(key===3||key===4)){adjust(active,key===4?1:-1);return;}
      if(editing){active.classList.remove('editing');updateHints();if(key!==1&&key!==2)return;}
    }
    if(key===5){if(active instanceof HTMLSelectElement)openSelect(active);else{active.click();updateHints();}return;}
    // A drop-down changes only with A (its list), so the d-pad moves on: down to the next
    // option, left back to the tabs.
    const next=area?nearest(targets(area),active,key):null;
    if(next){focus(next);return;}
    if(key===3)focus(currentTab()); // past the panel's left edge: back to the tabs
  }
  root.querySelectorAll('[data-view]').forEach(node=>node.onclick=()=>{ui.view=node.dataset.view;if(node.dataset.page)ui.page=node.dataset.page;render();});
  // Quit to launcher asks for a second press, so a stray A on the rail cannot end the session.
  const quit=root.querySelector('[data-quit]');const quitLabel=quit.querySelector('.nav-label');
  quit.onclick=()=>{if(quit.dataset.armed){send('quit');return;}quit.dataset.armed='1';quitLabel.textContent='Press again to quit';setTimeout(()=>{delete quit.dataset.armed;quitLabel.textContent='Quit to launcher';},4000);};
  root.querySelectorAll('[data-close]').forEach(node=>node.onclick=()=>{ui.view='none';render();});
  root.querySelector('[data-coop]').onclick=()=>{ui.coop=!ui.coop;if(ui.coop)ui.slot=3;else{send('portal',7,0);if(ui.slot===3)ui.slot=0;}render();};
  root.querySelector('[data-remove-top]').onclick=()=>send('portal',ui.slot===3?16:15,0);
  root.querySelector('[data-remove-bottom]').onclick=()=>send('portal',ui.slot===3?14:13,0);
  root.querySelector('[data-remove]').onclick=()=>send('portal',ui.slot===9?18:ui.slot===1?4:ui.slot===2?9:ui.slot===3?7:3,0);
  root.querySelector('[data-add]').onclick=()=>{const panel=root.querySelector('.figure-creator');panel.hidden=!panel.hidden;};
  root.querySelector('[data-import]').onclick=()=>bridge?.importFigure(ui.slot===3?1:0);
  root.querySelector('[data-create-figure]').onclick=()=>{const choice=Number(root.querySelector('#trap-create-character').value);if(Number.isInteger(choice)&&choice>=0){send('portal',ui.slot===3?10:5,choice);root.querySelector('.figure-creator').hidden=true;}};
  search.oninput=()=>{figures();icon();};
  // Everything applies straight away except resolution and shadow quality, which the game is
  // built at when it starts: changing either offers a restart.
  for(const id of ['trap-demo-res','trap-demo-quality'])root.querySelector('#'+id).addEventListener('change',()=>{ui.dirty=true;root.querySelector('[data-apply]').hidden=false;});
  root.querySelector('#trap-demo-glyphs').addEventListener('change',event=>send('glyphs',event.target.selectedIndex));
  root.querySelector('#trap-demo-fps').onchange=event=>send('fps',event.target.selectedIndex);
  root.querySelector('#trap-demo-audio').oninput=event=>{root.querySelector('[data-volume]').textContent=event.target.value+'%';send('volume',event.target.value);};
  root.querySelector('#trap-demo-counter').onchange=event=>send('counter',Number(event.target.checked));
  root.querySelector('#trap-demo-fullscreen').onchange=event=>send('fullscreen',Number(event.target.checked));
  root.querySelector('[data-apply]').onclick=()=>send('settings',root.querySelector('#trap-demo-res').selectedIndex,root.querySelector('#trap-demo-quality').selectedIndex,Number(root.querySelector('#trap-demo-fullscreen').checked),Number(root.querySelector('#trap-demo-counter').checked),0,root.querySelector('#trap-demo-glyphs').selectedIndex);
  document.addEventListener('keydown',event=>{
    if(selectPopup&&['ArrowUp','ArrowDown','Enter','Escape','Tab'].includes(event.key)){
      event.preventDefault();event.stopPropagation();
      if(event.key==='Enter')chooseSelect();else if(event.key==='Escape'||event.key==='Tab')closeSelect();else moveSelect(event.key==='ArrowUp'?-1:1);return;
    }
    if(event.key==='F10'){event.preventDefault();if(!event.repeat)send('minimize');return;}
    if(['F6','Insert'].includes(event.key)){event.preventDefault();send('close');return;}
    if(event.key==='Escape'){event.preventDefault();navigate(7);return;}
    if(event.key==='PageUp'||event.key==='PageDown'){event.preventDefault();navigate(event.key==='PageDown'?9:8);return;}
    const keys={ArrowUp:1,ArrowDown:2,ArrowLeft:3,ArrowRight:4};
    if(keys[event.key]&&!event.target.matches?.('[data-search]')){event.preventDefault();navigate(keys[event.key]);}
  });
  document.addEventListener('pointerdown',()=>root.classList.remove('pad-focus','zone-rail','zone-panel'));
  document.addEventListener('focusin',event=>{if(root.contains(event.target))mark(event.target);});
  window.portalReceive=receive;window.portalNavigate=navigate;
  icon();
  new QWebChannel(qt.webChannelTransport,channel=>{bridge=channel.objects.portal;bridge.changed.connect(receive);bridge.ready();bridge.snapshot(receive);bridge.preferences(applyPrefs);});
})();
