"""Explicit-route Hermes CLI workers. No installation or global config writes."""
from pathlib import Path
import argparse,json,subprocess,time,datetime,os

ROOT=Path(__file__).resolve().parents[1]

def build_command(route,prompt,budget=1200):
 return ['hermes','chat','--provider',route['provider'],'--model',route['model'],'--reasoning',route['reasoning'],'--ignore-user-config','--toolsets','web,file,terminal,skills','--query-file',str(prompt),'--format','stream-json','--max-turns','60','--run-budget',str(budget),'--source','tool']

def completed_ok(route,returncode,init,final):
 return returncode==0 and final.get('exit_code')==0 and bool(final.get('text')) and init.get('model')==route['model']

def main():
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument('--role',required=True);p.add_argument('--prompt',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--budget',type=int,default=1200);p.add_argument('--run',action='store_true')
 args=p.parse_args()
 preset=json.loads((ROOT/'team.json').read_text())
 if args.role not in preset['roles']:p.error('Unknown role')
 route=preset['roles'][args.role]
 if not args.prompt.is_file():p.error('Prompt file missing')
 cmd=build_command(route,args.prompt.resolve(),args.budget)
 if not args.run:print(json.dumps({'role':args.role,'route':route,'argv':cmd,'dry_run':True}));return 0
 args.output.mkdir(parents=True,exist_ok=True)
 receipt={'role':args.role,'requested_route':route,'argv':cmd,'started_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'status':'running','fallback_policy':'User config ignored for this invocation; no inherited fallback chain. Default profile auth retained.','security':'Toolset narrowing and prompt scope are not a filesystem sandbox.'}
 rp=args.output/'run-receipt.json';rp.write_text(json.dumps(receipt,ensure_ascii=False,indent=2))
 t=time.monotonic()
 with (args.output/'events.jsonl').open('w') as stdout,(args.output/'stderr.log').open('w') as stderr:
  proc=subprocess.Popen(cmd,stdout=stdout,stderr=stderr,cwd=str(args.prompt.parent),shell=False)
  receipt['pid']=proc.pid;rp.write_text(json.dumps(receipt,ensure_ascii=False,indent=2))
  try:rc=proc.wait(timeout=args.budget+120)
  except subprocess.TimeoutExpired:
   proc.terminate()
   try:rc=proc.wait(timeout=15)
   except subprocess.TimeoutExpired:proc.kill();rc=proc.wait()
   receipt['timeout']=True
 events=[]
 for line in (args.output/'events.jsonl').read_text().splitlines():
  try:events.append(json.loads(line))
  except json.JSONDecodeError:pass
 init=next((x for x in events if x.get('type')=='system' and x.get('subtype')=='init'),{})
 final=next((x for x in reversed(events) if x.get('type')=='result'),{})
 text=final.get('text','');(args.output/'final-response.md').write_text(text)
 ok=completed_ok(route,rc,init,final)
 receipt.update(exit_code=rc,status='completed' if ok else 'failed',session_id=final.get('session_id') or init.get('session_id'),startup_model=init.get('model'),model_identity_scope='CLI startup model, not an independently observed upstream response field',elapsed_seconds=round(time.monotonic()-t,3),tool_calls=sum(x.get('type')=='tool_use' for x in events),tokens=final.get('tokens'),finished_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
 rp.write_text(json.dumps(receipt,ensure_ascii=False,indent=2))
 print(json.dumps(receipt,ensure_ascii=False),flush=True)
 return 0 if ok else 1

if __name__=='__main__':raise SystemExit(main())
