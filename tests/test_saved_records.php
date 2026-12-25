<?php
// Чтение ID не должно вызывать INSERT/UPDATE и должно возвращать родителей/переводы.
define('ABSPATH',__DIR__);define('ARRAY_A','ARRAY_A');
function add_action(...$a){}
function current_user_can(...$a){return true;}
class WP_Error{function __construct(public $code,public $message,public $data=[]) {}}
function rest_ensure_response($v){return $v;}
class DB{
 public $posts='posts',$prefix='wp_';
 function prepare($sql,...$a){return [$sql,$a];}
 function get_row($p,$format){return $GLOBALS['records'][$p[1][0]]??null;}
 function get_col($p){$out=[];foreach($GLOBALS['records'] as $r)if($r['post_type']==='product'&&$r['trid']===$p[1][0])$out[]=$r['ID'];return $out;}
 function query($sql){throw new RuntimeException('Обработчик чтения выполнил запись: '.$sql);}
}
$wpdb=new DB();$records=[];
foreach([1=>['product',0,'pt'],2=>['product',0,'en'],11=>['product_variation',1,'pt'],21=>['product_variation',2,'en']] as $id=>$a)$records[$id]=['ID'=>$id,'post_type'=>$a[0],'post_parent'=>$a[1],'post_status'=>'draft','trid'=>10,'lang'=>$a[2]];
require __DIR__.'/../wordpress/rf-import-idempotency.php';
class Request{function __construct(public $ids){}function get_param($k){return $this->ids;}}
function check($v){if(!$v)throw new RuntimeException('Ошибка проверки сохранённых ID');}
$r=rf_import_saved_records(new Request('11,21'));check(count($r['records'])===4);
$r=rf_import_saved_records(new Request('2'));check(count($r['records'])===2);
check(rf_import_saved_records(new Request('99'))->code==='rf_saved_missing');
check(rf_import_saved_records(new Request('11 OR 1=1'))->code==='rf_saved_ids');
check(rf_import_saved_records(new Request(implode(',',range(1,101))))->code==='rf_saved_ids');
echo "Saved records: exact owners, translation peers, invalid IDs and read-only checks passed\n";
