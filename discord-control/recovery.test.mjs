import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync,mkdirSync,writeFileSync,readFileSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {spawnSync} from 'node:child_process';

test('Mac recovery changes only the existing temporary endpoint and detects repeated HTTP 530',t=>{
    const home=mkdtempSync(join(tmpdir(),'fc-recovery-'));
    t.after(()=>rmSync(home,{recursive:true,force:true}));
    const dir=join(home,'Library/Application Support/FC Manager Discord');
    mkdirSync(dir,{recursive:true});
    const file=join(dir,'server.env');
    const initial='DISCORD_APPLICATION_ID=123456789123456789\nDISCORD_PUBLIC_KEY='+'a'.repeat(64)+'\nPUBLIC_ORIGIN=https://old.trycloudflare.com\nPORT=3000\n';
    writeFileSync(file,initial);
    writeFileSync(join(home,'cloudflared'),`#!/bin/sh
echo 'https://new.trycloudflare.com'
exec sleep 10
`,{mode:0o700});
    writeFileSync(join(home,'mock.mjs'),`
        import timers from 'node:timers/promises';
        import {syncBuiltinESMExports} from 'node:module';
        timers.setTimeout=async()=>{};
        syncBuiltinESMExports();
        const real=fetch;
        globalThis.fetch=async(url,opts)=>{
            if(url.startsWith('http://127.0.0.1:'))return real(url,opts);
            if(url.startsWith('https://new.trycloudflare.com/'))return new Response('',{status:530});
            if(url!=='https://discord.com/api/v10/applications/@me')throw Error('unexpected request');
            if(opts.method==='PATCH')return Response.json(JSON.parse(opts.body));
            return Response.json({id:'123456789123456789',verify_key:'a'.repeat(64),
                interactions_endpoint_url:'https://'+process.env.ACTIVE+'.trycloudflare.com/discord'});
        };
    `);
    const run=active=>spawnSync(process.execPath,['--import',join(home,'mock.mjs'),'setup.mjs','1'],{
        cwd:new URL('.',import.meta.url),env:{HOME:home,PATH:home+':'+process.env.PATH,ACTIVE:active},
        input:'fake-token\n',encoding:'utf8',timeout:5000});
    const changed=run('another');
    assert.equal(changed.status,1);
    assert.match(changed.stderr,/주소가 변경/);
    assert.equal(readFileSync(file,'utf8'),initial);
    const broken=run('old');
    assert.equal(broken.status,75,broken.stderr);
    assert.equal(broken.stderr.match(/HTTP 530/g)?.length,3);
    assert.equal(readFileSync(file,'utf8'),initial.replace('old.','new.'));
    assert.equal(readFileSync(file+'.bak','utf8'),initial);
});
